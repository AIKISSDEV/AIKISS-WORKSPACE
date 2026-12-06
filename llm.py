"""
unit_id: llm
purpose: Endpoint-agnostic role router & telemetry wrapper delegating all model transport to api.py.
temporal_mode: full_sample
input_schema:
  - role: str
  - system_prompt: str
  - user_prompt: str
  - attempt: int
output_schema:
  - response_text: str
"""
from __future__ import annotations

import itertools
import os
import resource
import sys
import threading
import time
from typing import Any, Callable
import yaml

import api

if os.path.exists(".env"):
    with open(".env", encoding="utf-8") as _env_f:
        for _env_line in _env_f:
            _line = _env_line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _k, _v = _line.split("=", 1)
                os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))


class C:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    CYAN = "\033[36m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    RED = "\033[31m"
    MAGENTA = "\033[35m"
    BLUE = "\033[34m"


def get_rss_mb() -> float:
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss / (1024 * 1024) if sys.platform == "darwin" else rss / 1024


def run_with_spinner(label: str, fn: Callable[[], Any]) -> Any:
    stop_evt = threading.Event()
    t0 = time.perf_counter()
    frames = itertools.cycle(["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"])
    is_tty = sys.stdout.isatty()

    def _spin() -> None:
        while not stop_evt.is_set():
            elapsed = time.perf_counter() - t0
            frame = next(frames)
            if is_tty:
                sys.stdout.write(f"\r  {C.CYAN}{frame}{C.RESET} {label} {C.DIM}[{elapsed:5.1f}s]{C.RESET}")
                sys.stdout.flush()
            stop_evt.wait(0.1)

    thread = threading.Thread(target=_spin, daemon=True)
    if is_tty:
        thread.start()
    else:
        print(f"  ... {label}")

    try:
        return fn()
    finally:
        stop_evt.set()
        if is_tty:
            thread.join()
            sys.stdout.write("\r\033[2K")
            sys.stdout.flush()


class AgentRouter:
    """Routes agent roles per config.yaml and auto-escalates repeated failures via api.call_model."""

    def __init__(self, config_path: str = "config.yaml"):
        with open(config_path, "r", encoding="utf-8") as f:
            self.cfg = yaml.safe_load(f)

    def preflight_check(self, fallback_to_ollama: bool = False) -> bool:
        roles = self.cfg.get("roles", {})
        targets: dict[str, str] = {}
        for r_cfg in roles.values():
            prov = r_cfg.get("provider", "gemini")
            targets.setdefault(prov, r_cfg.get("model", ""))

        print(f"\n  {C.BOLD}0. PRE-FLIGHT ENDPOINT CHECK{C.RESET}")
        all_ok = True
        for prov, mod in targets.items():
            ok, msg = api.check_provider(prov, mod)
            if ok:
                print(f"    {C.GREEN}✓ {prov}{C.RESET} — {msg}")
            else:
                print(f"    {C.RED}✗ {prov}{C.RESET} — {msg}")
                all_ok = False

        if all_ok:
            return True

        if fallback_to_ollama:
            ok, msg = api.check_provider("ollama")
            if ok:
                print(f"    {C.YELLOW}↳ Switching all roles to local Ollama ({msg}) for this run.{C.RESET}")
                for role_cfg in self.cfg.get("roles", {}).values():
                    role_cfg["provider"] = "ollama"
                    role_cfg["model"] = "qwen2.5-coder:7b"
                    role_cfg["thinking"] = "low"
                return True
        return False

    def ask(self, role: str, system_prompt: str, user_prompt: str, attempt: int = 1, task_desc: str = "") -> str:
        role_cfg = self.cfg["roles"].get(role, self.cfg["roles"]["default"])
        escalate_at = self.cfg.get("execution", {}).get("auto_escalate_attempt", 3)

        escalated = False
        if attempt >= escalate_at and self.cfg.get("escalation_target"):
            esc = self.cfg["escalation_target"]
            if (esc.get("provider"), esc.get("model")) != (role_cfg.get("provider"), role_cfg.get("model")):
                role_cfg = esc
                escalated = True

        provider = role_cfg.get("provider", "gemini")
        model = role_cfg["model"]
        thinking = role_cfg.get("thinking", "high")
        prompt_chars = len(system_prompt) + len(user_prompt)

        esc_tag = f" {C.YELLOW}[ESCALATED]{C.RESET}" if escalated else ""
        desc_part = f" — {task_desc}" if task_desc else ""
        print(
            f"\n  {C.BOLD}{C.BLUE}▶ [{role.upper()}]{C.RESET}{esc_tag}{desc_part}\n"
            f"    {C.DIM}model={provider}:{model} | attempt={attempt} | prompt={prompt_chars:,} chars{C.RESET}"
        )

        t0 = time.perf_counter()
        out, usage = run_with_spinner(
            f"[{role.upper()}] generating response...",
            lambda: api.call_model(provider, model, system_prompt, user_prompt, thinking=thinking),
        )
        dt = time.perf_counter() - t0

        used = usage.get("model_used", model)
        in_tok = usage.get("in_tokens", 0)
        out_tok = usage.get("out_tokens", 0)
        thk_tok = usage.get("think_tokens", 0)
        extra = f", {usage['extra']}" if usage.get("extra") else ""
        thk_part = f", think={thk_tok}" if thk_tok else ""
        stats = f"via {used} | in={in_tok}, out={out_tok}{thk_part} tok{extra}, RSS={get_rss_mb():.0f}MB"

        preview = out.replace("\n", " ")[:110]
        print(
            f"  {C.GREEN}✓ [{role.upper()}]{C.RESET} completed in {C.BOLD}{dt:.1f}s{C.RESET}"
            f"{C.DIM} | {stats} | out={len(out):,} chars{C.RESET}\n"
            f"    {C.DIM}preview: {preview}...{C.RESET}"
        )
        return out