#!/usr/bin/env python3
"""
<aikiss>
{
  "unit_id": "cli",
  "purpose": "Interactive and one-shot terminal CLI for multi-LLM routing, credential setup, plain-text spec generation, incremental continuation, AST budget linting, vault search/inspection, project snapshots, and loop execution.",
  "temporal_mode": "full_sample",
  "inputs": {
    "commands": "request, continue, resume, save, load, projects, vault, lint, model, key, run, hardclean, clean, status, help, exit"
  },
  "outputs": {
    "artifacts": "updated .env, config.yaml, brief/goal.md, ARCH.md, projects/*, vault/*, and subprocess execution of clean.py / run.py / loop.py"
  }
}
</aikiss>
"""
# AIKISS: WORKSPACE by Milan Kazarka
# Author: Milan Kazarka (https://www.linkedin.com/in/milankazarka/ | milan.kazarka.office@gmail.com)
# Architecture: AIKISS (https://aikiss.dev)
from __future__ import annotations

import getpass
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
VENV_PYTHON = VENV_DIR / "bin" / "python3"
ENV_PATH = ROOT / ".env"
CONFIG_PATH = ROOT / "config.yaml"
BRIEF_DIR = ROOT / "brief"
GOAL_PATH = BRIEF_DIR / "goal.md"
ARCH_PATH = ROOT / "ARCH.md"
RESEARCH_LOG_PATH = ROOT / "RESEARCH_LOG.md"
SHORTLIST_PATH = ROOT / "VAULT_SHORTLIST.md"
DATA_DIR = ROOT / "data"
LIB_DIR = ROOT / "lib"
UNITS_DIR = ROOT / "units"
TESTS_DIR = ROOT / "tests"
HANDOFF_DIR = ROOT / "handoff"
HANDOFF_PATH = HANDOFF_DIR / "HANDOFF.md"
PROJECTS_DIR = ROOT / "projects"
PROJECT_STATE_PATH = ROOT / ".aikiss_projects.json"

PROJECT_DIRS = ("brief", "lib", "units", "tests", "data", "handoff")
PROJECT_FILES = ("ARCH.md", "RESEARCH_LOG.md", "VAULT_SHORTLIST.md")

CORE_PACKAGES = {
    "yaml": "pyyaml",
    "pytest": "pytest",
    "polars": "polars",
    "numpy": "numpy",
}

BLOCKED_PORT_ENV_VARS = (
    "PORT",
    "GRADIO_SERVER_PORT",
    "SERVER_PORT",
    "GRADIO_SERVER_NAME",
)


class C:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    CYAN = "\033[36m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    RED = "\033[31m"
    BLUE = "\033[34m"


def _missing_core_packages() -> list[str]:
    missing: list[str] = []
    for mod, pkg in CORE_PACKAGES.items():
        try:
            __import__(mod)
        except ModuleNotFoundError:
            missing.append(pkg)
    return missing


def bootstrap_env() -> None:
    """Uses active environment if core packages exist; otherwise creates .venv and installs them."""
    os.environ.setdefault("PIP_KEYRING_PROVIDER", "disabled")
    os.environ.setdefault("PIP_DISABLE_PIP_VERSION_CHECK", "1")

    if not _missing_core_packages():
        return

    resolved_venv = VENV_DIR.resolve()
    if not VENV_PYTHON.exists():
        print(f"  {C.CYAN}→ Creating local virtual environment at {resolved_venv}...{C.RESET}", flush=True)
        subprocess.run([sys.executable, "-m", "venv", str(resolved_venv)], check=True)

    if Path(sys.prefix).resolve() != resolved_venv:
        print(f"  {C.DIM}→ Switching to .venv Python ({VENV_PYTHON})...{C.RESET}", flush=True)
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), *sys.argv])

    missing = _missing_core_packages()
    if missing:
        print(f"  {C.YELLOW}→ Installing baseline packages into .venv: {', '.join(missing)}...{C.RESET}\n", flush=True)
        subprocess.run(
            [str(VENV_PYTHON), "-m", "pip", "install", "-v", "--progress-bar", "on", *missing],
            check=True,
        )
        print(f"\n  {C.GREEN}✓ Virtual environment ready.{C.RESET}", flush=True)


bootstrap_env()

import api
import ast_context
import config_loader
import vault_tool


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    for var in BLOCKED_PORT_ENV_VARS:
        env.pop(var, None)
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _run_script(script_name: str, args: list[str] | None = None) -> int:
    proc = subprocess.run(
        [sys.executable, "-u", str(ROOT / script_name), *(args or [])],
        cwd=str(ROOT),
        env=_child_env(),
        check=False,
    )
    return proc.returncode


def load_env_file() -> None:
    config_loader.load_env_file(ENV_PATH)


def save_env_var(var_name: str, val: str) -> None:
    clean_key = var_name.strip()
    if not clean_key or clean_key in BLOCKED_PORT_ENV_VARS:
        return
    clean_val = val.strip().strip('"').strip("'")
    os.environ[clean_key] = clean_val
    lines: list[str] = []
    if ENV_PATH.exists():
        lines = [
            ln for ln in ENV_PATH.read_text(encoding="utf-8").splitlines()
            if not ln.strip().startswith(f"{clean_key}=")
        ]
    lines.append(f'{clean_key}="{clean_val}"')
    ENV_PATH.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def load_config() -> dict:
    return config_loader.load_config(config_loader.DEFAULT_CONFIG_PATH)


def save_config(cfg: dict) -> None:
    config_loader.save_config(cfg, config_loader.DEFAULT_CONFIG_PATH)


# ---------------------------------------------------------------------------
# Project Snapshot & Load Helpers (./projects/<YYYYMMDD-HHMMSS>_<8char>/)
# ---------------------------------------------------------------------------

def _new_project_id() -> str:
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    rand8 = secrets.token_hex(4)  # 8 lowercase hex chars
    return f"{ts}_{rand8}"


def _load_project_state() -> dict:
    if PROJECT_STATE_PATH.exists():
        try:
            data = json.loads(PROJECT_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("active_id", None)
                data.setdefault("projects", {})
                return data
        except Exception:
            pass
    return {"active_id": None, "projects": {}}


def _save_project_state(state: dict) -> None:
    PROJECT_STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _workspace_has_project_data() -> bool:
    if GOAL_PATH.exists() or ARCH_PATH.exists() or HANDOFF_PATH.exists():
        return True
    for d_name in PROJECT_DIRS:
        p = ROOT / d_name
        if p.exists() and any(item.name != "__init__.py" and not item.name.startswith(".") for item in p.rglob("*") if item.is_file()):
            return True
    return False


def _extract_goal_summary() -> str:
    if not GOAL_PATH.exists():
        return ""
    for line in GOAL_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip().lstrip("#").strip()
        if s and s.lower() not in {"objective", "input data & exact schemas", "pipeline stages & constraints", "acceptance criteria & output artifacts"}:
            return s[:120]
    return ""


def _copy_dir_contents(src_dir: Path, dst_dir: Path) -> None:
    if not src_dir.exists():
        return
    dst_dir.mkdir(parents=True, exist_ok=True)
    for item in src_dir.rglob("*"):
        if item.is_file():
            rel = item.relative_to(src_dir)
            out_file = dst_dir / rel
            out_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, out_file)


def _clear_workspace_project_artifacts() -> None:
    for d_name in PROJECT_DIRS:
        p = ROOT / d_name
        if p.exists():
            shutil.rmtree(p)
    for f_name in PROJECT_FILES:
        p = ROOT / f_name
        if p.exists():
            p.unlink()


def save_project_snapshot(project_id: str | None = None, mark_status: str | None = None) -> str | None:
    """Snapshots active workspace files/dirs into ./projects/<project_id>/ and updates state."""
    state = _load_project_state()
    pid = project_id or state.get("active_id")
    if not pid:
        if not _workspace_has_project_data():
            return None
        pid = _new_project_id()

    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    snap_dir = PROJECTS_DIR / pid
    if snap_dir.exists():
        shutil.rmtree(snap_dir)
    snap_dir.mkdir(parents=True, exist_ok=True)

    for d_name in PROJECT_DIRS:
        _copy_dir_contents(ROOT / d_name, snap_dir / d_name)

    for f_name in PROJECT_FILES:
        src_f = ROOT / f_name
        if src_f.exists() and src_f.is_file():
            shutil.copy2(src_f, snap_dir / f_name)

    now_iso = datetime.now().isoformat(timespec="seconds")
    prev_meta = state["projects"].get(pid, {})
    existing_status = prev_meta.get("status", "in_progress")
    if mark_status in {"in_progress", "finished"}:
        final_status = mark_status
    elif HANDOFF_PATH.exists():
        final_status = "finished"
    else:
        final_status = existing_status

    goal_summary = _extract_goal_summary() or prev_meta.get("goal", "")
    state["projects"][pid] = {
        "id": pid,
        "created_at": prev_meta.get("created_at", now_iso),
        "updated_at": now_iso,
        "status": final_status,
        "goal": goal_summary,
    }
    state["active_id"] = pid
    _save_project_state(state)
    return pid


def save_project_handler(arg: str = "") -> None:
    """Explicitly saves the current workspace (or a named snapshot ID) into ./projects/."""
    custom_id = arg.strip() or None
    if not _workspace_has_project_data():
        print(f"  {C.YELLOW}⚠ Nothing to save: workspace has no project files or artifacts.{C.RESET}")
        return
    saved_id = save_project_snapshot(custom_id)
    if not saved_id:
        print(f"  {C.YELLOW}⚠ Could not save project snapshot.{C.RESET}")
        return
    state = _load_project_state()
    st = state.get("projects", {}).get(saved_id, {}).get("status", "in_progress")
    badge = f"{C.GREEN}finished{C.RESET}" if st == "finished" else f"{C.YELLOW}in_progress{C.RESET}"
    print(f"  {C.GREEN}✓ Saved project snapshot to ./projects/{C.BOLD}{saved_id}{C.RESET} [{badge}].{C.RESET}")


def _resolve_project_id(query: str, state: dict) -> str | None:
    q = query.strip()
    if not q:
        return None
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    disk_ids = sorted(d.name for d in PROJECTS_DIR.iterdir() if d.is_dir())
    known_ids = list(state.get("projects", {}).keys())
    all_ids = list(dict.fromkeys([*disk_ids, *known_ids]))

    if q in all_ids:
        return q
    suffix_matches = [pid for pid in all_ids if pid.endswith(f"_{q}") or pid.endswith(q)]
    if len(suffix_matches) == 1:
        return suffix_matches[0]
    prefix_matches = [pid for pid in all_ids if pid.startswith(q)]
    if len(prefix_matches) == 1:
        return prefix_matches[0]
    return None


def list_projects() -> None:
    state = _load_project_state()
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    disk_ids = sorted(d.name for d in PROJECTS_DIR.iterdir() if d.is_dir())
    active_id = state.get("active_id")

    if not disk_ids:
        print(f"  {C.DIM}No saved projects in ./projects/ yet.{C.RESET}")
        return

    print(f"\n  {C.BOLD}Saved Projects (./projects/):{C.RESET}")
    for pid in disk_ids:
        meta = state.get("projects", {}).get(pid, {})
        st = meta.get("status", "finished" if (PROJECTS_DIR / pid / "handoff" / "HANDOFF.md").exists() else "in_progress")
        badge = f"{C.GREEN}finished{C.RESET}" if st == "finished" else f"{C.YELLOW}in_progress{C.RESET}"
        active_mark = f" {C.CYAN}(active){C.RESET}" if pid == active_id else ""
        goal_txt = f" — {meta['goal']}" if meta.get("goal") else ""
        print(f"    • {C.BOLD}{pid}{C.RESET} [{badge}]{active_mark}{C.DIM}{goal_txt}{C.RESET}")
    print()


def load_project(target_query: str = "") -> None:
    q = target_query.strip()
    if not q:
        list_projects()
        return

    state = _load_project_state()
    target_id = _resolve_project_id(q, state)
    if not target_id or not (PROJECTS_DIR / target_id).is_dir():
        print(f"  {C.RED}✗ Project '{q}' not found in ./projects/.{C.RESET}")
        list_projects()
        return

    current_id = state.get("active_id")
    if current_id and current_id != target_id and _workspace_has_project_data():
        saved_id = save_project_snapshot(current_id)
        if saved_id:
            print(f"  {C.DIM}→ Saved current workspace to ./projects/{saved_id}/{C.RESET}", flush=True)

    snap_dir = PROJECTS_DIR / target_id
    _clear_workspace_project_artifacts()

    for d_name in PROJECT_DIRS:
        _copy_dir_contents(snap_dir / d_name, ROOT / d_name)

    for f_name in PROJECT_FILES:
        src_f = snap_dir / f_name
        if src_f.exists() and src_f.is_file():
            shutil.copy2(src_f, ROOT / f_name)

    meta = state.get("projects", {}).get(target_id, {})
    st = meta.get("status", "finished" if HANDOFF_PATH.exists() else "in_progress")
    state["active_id"] = target_id
    state.setdefault("projects", {})[target_id] = {
        "id": target_id,
        "created_at": meta.get("created_at", datetime.now().isoformat(timespec="seconds")),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "status": st,
        "goal": meta.get("goal") or _extract_goal_summary(),
    }
    _save_project_state(state)

    badge = f"{C.GREEN}finished{C.RESET}" if st == "finished" else f"{C.YELLOW}in_progress{C.RESET}"
    print(f"  {C.GREEN}✓ Loaded project {C.BOLD}{target_id}{C.RESET} [{badge}].{C.RESET}")
    if state["projects"][target_id].get("goal"):
        print(f"  {C.DIM}  Goal: {state['projects'][target_id]['goal']}{C.RESET}")


def get_vault_dir(cfg: dict | None = None) -> Path:
    active_cfg = cfg if cfg is not None else load_config()
    v_rel = active_cfg.get("vault", {}).get("dir", "vault")
    p = Path(v_rel)
    return p if p.is_absolute() else (ROOT / p).resolve()


def _check_configured_providers(cfg: dict | None = None) -> tuple[bool, list[tuple[str, str, bool, str]]]:
    load_env_file()
    active_cfg = cfg if cfg is not None else load_config()
    roles = active_cfg.get("roles", {})
    active_providers: dict[str, str] = {}
    for role_name in roles:
        prov, mod, _, _ = config_loader.resolve_role_config(active_cfg, role_name)
        active_providers.setdefault(prov, mod)

    statuses: list[tuple[str, str, bool, str]] = []
    all_ok = True
    for prov, mod in active_providers.items():
        ok, msg = api.check_provider(prov, mod, active_cfg)
        statuses.append((prov, mod, ok, msg))
        if not ok:
            all_ok = False
    return all_ok, statuses


def verify_active_providers(prompt_if_missing: bool = True, cfg: dict | None = None) -> None:
    active_cfg = cfg if cfg is not None else load_config()
    _, statuses = _check_configured_providers(active_cfg)
    can_prompt = prompt_if_missing and sys.stdin.isatty()
    for prov, mod, ok, msg in statuses:
        if ok:
            print(f"  {C.GREEN}✓ {prov}{C.RESET} ({mod}) — {msg}", flush=True)
        else:
            print(f"  {C.YELLOW}⚠ {prov}{C.RESET} ({mod}) — {msg}", flush=True)
            if can_prompt:
                rt = config_loader.resolve_provider_runtime(active_cfg, prov)
                if rt["api_key_env"] or rt["base_url_env"]:
                    configure_credentials(prov)


def _resolve_provider_alias(cfg: dict, raw_name: str) -> str:
    key = raw_name.strip().lower()
    providers = cfg.get("providers") or {}
    if key in providers:
        return key
    if key == "claude" and "anthropic" in providers:
        return "anthropic"
    if key == "openai_compat":
        for p_name, p_cfg in providers.items():
            if isinstance(p_cfg, dict) and str(p_cfg.get("dialect", "")).lower() == "openai_compat":
                if not p_cfg.get("api_key_required", True):
                    return p_name
        for p_name, p_cfg in providers.items():
            if isinstance(p_cfg, dict) and str(p_cfg.get("dialect", "")).lower() == "openai_compat":
                return p_name
    return key


def configure_credentials(target_provider: str = "") -> None:
    load_env_file()
    raw_arg = target_provider.strip()

    if "=" in raw_arg:
        k, v = raw_arg.split("=", 1)
        if k.strip() and v.strip():
            save_env_var(k.strip(), v.strip())
            print(f"  {C.GREEN}✓ Saved {k.strip()} to .env{C.RESET}")
            return
    parts = raw_arg.split(maxsplit=1)
    if len(parts) == 2 and parts[0].isupper():
        save_env_var(parts[0], parts[1])
        print(f"  {C.GREEN}✓ Saved {parts[0]} to .env{C.RESET}")
        return

    if not sys.stdin.isatty():
        print(f"  {C.YELLOW}Usage in non-interactive mode: key <VAR_NAME> <VALUE>{C.RESET}")
        return

    cfg = load_config()
    providers = cfg.get("providers") or {}
    prov = _resolve_provider_alias(cfg, raw_arg) if raw_arg else ""

    if not prov:
        configurable: list[str] = []
        print(f"\n  {C.BOLD}Configure Provider Credentials & Endpoints:{C.RESET}")
        for p_name in providers:
            rt = config_loader.resolve_provider_runtime(cfg, p_name)
            if not rt["api_key_env"] and not rt["base_url_env"]:
                continue
            configurable.append(p_name)
            details = ", ".join(x for x in (rt["api_key_env"], rt["base_url_env"]) if x)
            print(f"    {len(configurable)}. {rt['label']} ({details})")
        if not configurable:
            print(f"  {C.YELLOW}No configurable providers defined in config.yaml.{C.RESET}")
            return
        choice = input(f"  Select [1-{len(configurable)}, Enter=1]: ").strip() or "1"
        if choice.isdigit() and 1 <= int(choice) <= len(configurable):
            prov = configurable[int(choice) - 1]
        else:
            prov = _resolve_provider_alias(cfg, choice)

    rt = config_loader.resolve_provider_runtime(cfg, prov)

    if rt["base_url_env"] and (not rt["api_key_required"] or rt["dialect"] in {"ollama", "openai_compat"}):
        cur_url = rt["base_url"]
        prompt_url = (
            input(f"  {rt['base_url_env']} [{cur_url}]: ").strip()
            if not rt["api_key_required"]
            else input(f"  {rt['base_url_env']} override [{cur_url}] (Enter to keep): ").strip()
        )
        if prompt_url:
            save_env_var(rt["base_url_env"], prompt_url)

    var_name = rt["api_key_env"]
    if var_name:
        if rt["api_key_required"]:
            entered = getpass.getpass(f"  {C.BOLD}Paste {var_name}{C.RESET} (hidden, Enter to skip): ").strip()
            if not entered:
                print(f"  {C.YELLOW}⚠ Skipped {var_name}.{C.RESET}")
                return
            save_env_var(var_name, entered)
        else:
            entered = getpass.getpass("  API Key (hidden, Enter if local/none): ").strip()
            if entered:
                save_env_var(var_name, entered)

    ok, msg = api.check_provider(rt["name"], cfg=cfg)
    if ok:
        print(f"  {C.GREEN}✓ Verified {rt['label']}{C.RESET} — {msg}")
    else:
        print(f"  {C.YELLOW}⚠ Check note ({rt['label']}):{C.RESET} {msg}")


def _apply_single_provider(cfg: dict, prov: str, model_override: str = "") -> tuple[str, str]:
    rt = config_loader.resolve_provider_runtime(cfg, prov)
    override = model_override.strip()
    arch_model = override or rt["architect_model"] or rt["default_model"]
    coder_model = override or rt["coder_model"] or rt["default_model"]
    if not arch_model or not coder_model:
        raise ValueError(f"Provider '{prov}' has no default/architect/coder model in config.yaml.")

    roles = cfg.setdefault("roles", {})
    role_names = list(dict.fromkeys([*roles.keys(), "default", "anna", "librarian", "po", "coder", "qa", "researcher"]))
    for r in role_names:
        is_coder_tier = r in {"po", "coder", "librarian"}
        roles[r] = {
            "provider": rt["name"],
            "model": coder_model if is_coder_tier else arch_model,
            "thinking": "low" if is_coder_tier else "high",
        }
    cfg["escalation_target"] = {"provider": rt["name"], "model": arch_model, "thinking": "medium"}
    save_config(cfg)
    return arch_model, coder_model


def _interactive_provider_setup(cfg: dict, allow_skip: bool = False) -> None:
    roles = cfg.setdefault("roles", {})
    providers = list((cfg.get("providers") or {}).keys())
    has_hybrid = isinstance(cfg.get("hybrid_defaults"), dict) and bool(cfg.get("hybrid_defaults"))

    menu_entries: list[str] = []
    print(f"\n  {C.BOLD}Which LLM provider do you want to use?{C.RESET}")
    for p_name in providers:
        rt = config_loader.resolve_provider_runtime(cfg, p_name)
        menu_entries.append(p_name)
        hint_env = rt["api_key_env"] or rt["base_url_env"] or "local"
        print(f"    {len(menu_entries)}. {rt['label']} ({hint_env})")
    if has_hybrid:
        hyb = config_loader.get_hybrid_defaults(cfg)
        menu_entries.append("hybrid")
        print(
            f"    {len(menu_entries)}. Hybrid ({hyb['coder_provider']}:{hyb['coder_model']} coder + "
            f"{hyb['architect_provider']}:{hyb['architect_model']} architect)"
        )

    max_idx = len(menu_entries)
    if allow_skip:
        print("    0. Skip for now (go to CLI prompt)")
        choice = input(f"  Select provider [1-{max_idx}, 0=skip, Enter=1]: ").strip() or "1"
        if choice == "0":
            return
    else:
        choice = input(f"  Select provider [1-{max_idx}, Enter to cancel]: ").strip()
        if not choice:
            return

    if choice.isdigit() and 1 <= int(choice) <= max_idx:
        selected = menu_entries[int(choice) - 1]
    else:
        selected = _resolve_provider_alias(cfg, choice)

    if selected == "hybrid" and has_hybrid:
        hyb = config_loader.get_hybrid_defaults(cfg)
        coder_prov = hyb["coder_provider"]
        arch_prov = hyb["architect_provider"]
        esc_prov = hyb["escalation_provider"]
        local_models = api.list_available_models(coder_prov, cfg)
        hint = f" (detected: {', '.join(local_models[:4])})" if local_models else ""
        slm = (
            input(f"  Local {coder_prov} model for PO/Coder/Librarian [{hyb['coder_model']}]{hint}: ").strip()
            or hyb["coder_model"]
        )
        cloud = (
            input(f"  Cloud {arch_prov} model for Anna/QA [{hyb['architect_model']}]: ").strip()
            or hyb["architect_model"]
        )
        for r in ("anna", "qa", "researcher", "default"):
            roles[r] = {"provider": arch_prov, "model": cloud, "thinking": hyb["architect_thinking"]}
        for r in ("po", "coder", "librarian"):
            roles[r] = {"provider": coder_prov, "model": slm, "thinking": hyb["coder_thinking"]}
        cfg["escalation_target"] = {
            "provider": esc_prov,
            "model": cloud,
            "thinking": hyb["escalation_thinking"],
        }
        save_config(cfg)
        print(f"  {C.GREEN}✓ Configured Hybrid ({slm} + {cloud}).{C.RESET}")
        verify_active_providers(prompt_if_missing=True, cfg=cfg)
        return

    if selected not in (cfg.get("providers") or {}):
        print("  Invalid choice.")
        return

    rt = config_loader.resolve_provider_runtime(cfg, selected)
    default_mod = rt["architect_model"] or rt["default_model"]
    discovered = api.list_available_models(selected, cfg)
    if discovered:
        print(f"  {C.DIM}Available models: {', '.join(discovered[:8])}{C.RESET}")
        default_mod = discovered[0]

    if allow_skip and rt["api_key_required"]:
        arch_mod, coder_mod = _apply_single_provider(cfg, selected, "")
    else:
        selected_mod = input(f"  Model name [{default_mod}]: ").strip() or default_mod
        arch_mod, coder_mod = _apply_single_provider(cfg, selected, selected_mod)

    label = arch_mod if arch_mod == coder_mod else f"architect={arch_mod}, coder={coder_mod}"
    print(f"  {C.GREEN}✓ Active LLM routing set to {selected} ({label}).{C.RESET}")
    verify_active_providers(prompt_if_missing=True, cfg=cfg)


def handle_model_switch(arg: str = "", cfg: dict | None = None) -> dict:
    active_cfg = cfg if cfg is not None else load_config()
    roles = active_cfg.setdefault("roles", {})
    anna_prov, anna_mod, _, _ = config_loader.resolve_role_config(active_cfg, "anna")
    coder_prov, coder_mod, _, _ = config_loader.resolve_role_config(active_cfg, "coder")
    providers = active_cfg.get("providers") or {}
    has_hybrid = isinstance(active_cfg.get("hybrid_defaults"), dict) and bool(active_cfg.get("hybrid_defaults"))

    tokens = arg.strip().split()
    if tokens:
        raw_target = tokens[0].lower()
        if raw_target == "hybrid" and has_hybrid:
            hyb = config_loader.get_hybrid_defaults(active_cfg)
            slm = tokens[1] if len(tokens) > 1 else hyb["coder_model"]
            cloud = tokens[2] if len(tokens) > 2 else hyb["architect_model"]
            for r in ("anna", "qa", "researcher", "default"):
                roles[r] = {
                    "provider": hyb["architect_provider"],
                    "model": cloud,
                    "thinking": hyb["architect_thinking"],
                }
            for r in ("po", "coder", "librarian"):
                roles[r] = {
                    "provider": hyb["coder_provider"],
                    "model": slm,
                    "thinking": hyb["coder_thinking"],
                }
            active_cfg["escalation_target"] = {
                "provider": hyb["escalation_provider"],
                "model": cloud,
                "thinking": hyb["escalation_thinking"],
            }
            save_config(active_cfg)
            print(f"  {C.GREEN}✓ Switched config.yaml to Hybrid (coder={slm}, architect={cloud}).{C.RESET}")
            verify_active_providers(prompt_if_missing=sys.stdin.isatty(), cfg=active_cfg)
            return active_cfg

        prov = _resolve_provider_alias(active_cfg, raw_target)
        if prov not in providers:
            valid_list = [*providers.keys(), *(["hybrid"] if has_hybrid else [])]
            print(f"  {C.YELLOW}Unknown provider '{tokens[0]}'. Use: {' | '.join(valid_list)}{C.RESET}")
            return active_cfg

        model_override = " ".join(tokens[1:]).strip()
        arch_m, coder_m = _apply_single_provider(active_cfg, prov, model_override)
        label = arch_m if arch_m == coder_m else f"architect={arch_m}, coder={coder_m}"
        print(f"  {C.GREEN}✓ Switched roles in config.yaml to {prov} ({label}).{C.RESET}")
        verify_active_providers(prompt_if_missing=sys.stdin.isatty(), cfg=active_cfg)
        return active_cfg

    print(f"\n  {C.BOLD}Current Model Routing (config.yaml):{C.RESET}")
    print(f"    • Architect / QA / Researcher : {C.CYAN}{anna_prov}:{anna_mod}{C.RESET}")
    print(f"    • Coder / PO / Librarian      : {C.CYAN}{coder_prov}:{coder_mod}{C.RESET}")

    if not sys.stdin.isatty():
        valid_list = [*providers.keys(), *(["hybrid"] if has_hybrid else [])]
        print(f"  {C.DIM}Usage: model <{'|'.join(valid_list)}> [model_name]{C.RESET}")
        return active_cfg

    _interactive_provider_setup(active_cfg, allow_skip=False)
    return active_cfg


def inspect_brief_datasets() -> str:
    if not BRIEF_DIR.exists():
        return "No brief/ directory found."
    notes: list[str] = []
    for f in sorted(BRIEF_DIR.iterdir()):
        if f.suffix in {".db", ".sqlite", ".sqlite3"}:
            try:
                conn = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
                tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
                for t in tables:
                    cols = [f"{r[1]} ({r[2]})" for r in conn.execute(f"PRAGMA table_info({t})").fetchall()]
                    cnt = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                    notes.append(f"- SQLite `{f.name}` -> table `{t}` ({cnt:,} rows): {', '.join(cols)}")
                conn.close()
            except Exception as exc:
                notes.append(f"- SQLite `{f.name}` (schema read error: {exc})")
        elif f.suffix in {".parquet", ".csv"}:
            notes.append(f"- Data file `brief/{f.name}` ({f.stat().st_size / (1024*1024):.1f} MB)")
    return "\n".join(notes) if notes else "No dataset files detected in brief/."


def _read_vault_tree_context(cfg: dict) -> str:
    vault_dir = get_vault_dir(cfg)
    tree_path = vault_dir / "TREE.md"
    if not tree_path.exists():
        return "(vault empty)"
    return tree_path.read_text(encoding="utf-8")[:6000]


def _get_lib_manifests_summary() -> str:
    lib_dir = ROOT / "lib"
    if not lib_dir.exists():
        return "none"
    items: list[str] = []
    for py_file in sorted(lib_dir.glob("*.py")):
        if py_file.name == "__init__.py":
            continue
        try:
            manifest = ast_context.extract_manifest(py_file.read_text(encoding="utf-8"))
            items.append(f"lib/{py_file.name}: {json.dumps(manifest, separators=(',', ':'))}")
        except Exception:
            items.append(f"lib/{py_file.name}")
    return "; ".join(items) if items else "none"


def _read_multiline_prompt(inline_text: str, prompt_header: str) -> str:
    text = inline_text.strip()
    if text:
        return text
    if not sys.stdin.isatty():
        print(f"  {C.YELLOW}No inline prompt text supplied in non-interactive mode.{C.RESET}")
        return ""
    print(f"\n  {C.CYAN}{prompt_header}{C.RESET}")
    print(f"  {C.DIM}(Finish with an empty line, or type 'cancel' to abort){C.RESET}")
    lines: list[str] = []
    while True:
        try:
            line = input("  > ")
        except EOFError:
            break
        if line.strip().lower() == "cancel":
            print("  Cancelled.")
            return ""
        if not line.strip() and lines:
            break
        if line.strip():
            lines.append(line)
    return "\n".join(lines).strip()


def draft_goal_markdown(plain_request: str) -> str:
    load_env_file()
    cfg = load_config()
    exec_cfg = cfg.get("execution", {})
    max_file_lines = int(exec_cfg.get("max_file_lines", 300))
    max_class_lines = int(exec_cfg.get("max_class_lines", 250))

    provider, model, thinking, _ = config_loader.resolve_role_config(cfg, "anna")

    print(f"  {C.DIM}→ Inspecting brief/ datasets & vault capabilities...{C.RESET}", flush=True)
    data_context = inspect_brief_datasets()
    existing_goal = GOAL_PATH.read_text(encoding="utf-8") if GOAL_PATH.exists() else ""
    vault_tree = _read_vault_tree_context(cfg)

    system_prompt = (
        "You are ANNA, principal systems architect for AIKISS: WORKSPACE (AIKISS v2 runtime).\n"
        "Rewrite the user's plain-text goal into a crisp, unambiguous `brief/goal.md` specification.\n"
        f"Keep AIKISS modularity in mind: shared typed classes/functions belong in `lib/` and atomic CLI pipeline stages in `units/` "
        f"(strict budgets: <= {max_file_lines} lines/file, <= {max_class_lines} lines/class).\n"
        "Include these exact sections:\n"
        "1. `# Objective` (clear problem statement & target deliverable)\n"
        "2. `# Input Data & Exact Schemas` (reference exact filenames, tables, and column names discovered)\n"
        "3. `# Pipeline Stages & Constraints` (deterministic stages, `lib/` vs `units/` boundaries, strict anti-look-ahead/correctness rules)\n"
        "4. `# Acceptance Criteria & Output Artifacts` (exact output paths in `data/` or `handoff/` and verifiable metrics)\n"
        "Output ONLY valid Markdown for `brief/goal.md` without wrapping fences."
    )

    user_prompt = (
        f"## USER PLAIN-TEXT REQUEST\n{plain_request}\n\n"
        f"## DETECTED BRIEF DATASETS\n{data_context}\n\n"
        f"## EXISTING VAULT CAPABILITY TREE (vault/TREE.md)\n{vault_tree}\n\n"
        f"## PREVIOUS GOAL.MD (IF ANY)\n{existing_goal[:2500]}"
    )

    print(f"  {C.DIM}→ Drafting specification via {provider}:{model}...{C.RESET}", flush=True)
    md, _ = api.call_model(provider, model, system_prompt, user_prompt, thinking=thinking, timeout_s=60, cfg=cfg)
    md = re.sub(r"^```(?:markdown|md)?\n|\n```$", "", md.strip()).strip()
    return md + "\n"


def draft_continuation_plan(additions: str) -> tuple[str, str]:
    """Evolves brief/goal.md and ARCH.md incrementally based on existing state, results, and handoff."""
    load_env_file()
    cfg = load_config()
    exec_cfg = cfg.get("execution", {})
    max_file_lines = int(exec_cfg.get("max_file_lines", 300))
    max_class_lines = int(exec_cfg.get("max_class_lines", 250))

    provider, model, thinking, _ = config_loader.resolve_role_config(cfg, "anna")

    data_context = inspect_brief_datasets()
    existing_goal = GOAL_PATH.read_text(encoding="utf-8") if GOAL_PATH.exists() else "(none)"
    existing_arch = ARCH_PATH.read_text(encoding="utf-8") if ARCH_PATH.exists() else "(none)"
    existing_handoff = HANDOFF_PATH.read_text(encoding="utf-8") if HANDOFF_PATH.exists() else "(no handoff yet)"
    primer_text = (ROOT / "PRIMER.md").read_text(encoding="utf-8") if (ROOT / "PRIMER.md").exists() else ""
    vault_tree = _read_vault_tree_context(cfg)
    lib_summary = _get_lib_manifests_summary()

    data_files = [
        f"data/{f.name} ({f.stat().st_size:,} bytes)"
        for f in sorted((ROOT / "data").iterdir())
        if f.is_file() and not f.name.startswith(".")
    ] if (ROOT / "data").exists() else []
    handoff_files = [
        f"handoff/{f.name} ({f.stat().st_size:,} bytes)"
        for f in sorted(HANDOFF_DIR.iterdir())
        if f.is_file() and not f.name.startswith(".")
    ] if HANDOFF_DIR.exists() else []

    system_prompt = (
        "You are ANNA, principal systems architect for AIKISS: WORKSPACE (AIKISS v2 runtime).\n"
        "The user wants to CONTINUE an existing workspace with new additions/extensions, taking into account "
        "the current `brief/goal.md`, `ARCH.md`, `lib/` components, generated `data/` artifacts, `handoff/HANDOFF.md` results, and `vault/TREE.md`.\n"
        "Follow PRIMER.md conventions strictly.\n\n"
        "Return BOTH updated files using exact fenced blocks:\n"
        "```file:brief/goal.md\n<updated full goal.md incorporating prior goals + new additions>\n```\n"
        "```file:ARCH.md\n<updated full ARCH.md>\n```\n\n"
        "CRITICAL RULES FOR `ARCH.md`:\n"
        "1. Preserve every existing `### UNIT: <id>` block whose contract and implementation remain valid — keep its `- status: verified` (or current status) untouched so verified work is NOT needlessly re-run.\n"
        "2. If an existing unit must be modified to support the addition, update its spec and set `- status: ready_for_dev`.\n"
        f"3. Keep every unit compact (<= {max_file_lines} lines/file, <= {max_class_lines} lines/class) and extract reusable typed logic into `lib/` where appropriate.\n"
        "4. Append new sequential `### UNIT: <id>` blocks (e.g. `06_...`) with `- status: ready_for_dev` (or `planned`) that consume the existing verified `data/...` outputs and fulfill the new additions.\n"
        "5. Maintain exact `### UNIT: <id>`, `- status:`, `- input:`, `- output:` formatting required by `loop.py`."
    )

    user_prompt = (
        f"## PRIMER\n{primer_text[:4000]}\n\n"
        f"## USER ADDITIONS / CONTINUATION REQUEST\n{additions}\n\n"
        f"## CURRENT brief/goal.md\n{existing_goal}\n\n"
        f"## CURRENT ARCH.md\n{existing_arch}\n\n"
        f"## EXISTING HANDOFF RESULTS (handoff/HANDOFF.md)\n{existing_handoff[:6000]}\n\n"
        f"## EXISTING VAULT CAPABILITY TREE (vault/TREE.md)\n{vault_tree}\n\n"
        f"## EXISTING ARTIFACTS IN lib/, data/ & handoff/\n"
        f"- brief datasets:\n{data_context}\n"
        f"- lib/ components: {lib_summary}\n"
        f"- data/ files: {', '.join(data_files) if data_files else 'none'}\n"
        f"- handoff/ files: {', '.join(handoff_files) if handoff_files else 'none'}"
    )

    print(f"  {C.DIM}→ Analyzing existing ARCH.md, lib/, data/, handoff/, and vault/ via {provider}:{model}...{C.RESET}", flush=True)
    raw_resp, _ = api.call_model(provider, model, system_prompt, user_prompt, thinking=thinking, timeout_s=90, cfg=cfg)

    m_goal = re.search(r"```file:brief/goal\.md\n(.*?)```", raw_resp, re.DOTALL)
    m_arch = re.search(r"```file:ARCH\.md\n(.*?)```", raw_resp, re.DOTALL)
    if not m_goal or not m_arch:
        raise RuntimeError("Model did not return both ```file:brief/goal.md``` and ```file:ARCH.md``` blocks.")

    return m_goal.group(1).strip() + "\n", m_arch.group(1).strip() + "\n"


def handle_ast_lint() -> None:
    cfg = load_config()
    exec_cfg = cfg.get("execution", {})
    max_file_lines = int(exec_cfg.get("max_file_lines", 300))
    max_class_lines = int(exec_cfg.get("max_class_lines", 250))

    targets: list[Path] = []
    for folder in ("lib", "units", "tests"):
        d = ROOT / folder
        if d.exists():
            targets.extend(sorted(p for p in d.glob("*.py") if p.name != "__init__.py"))

    if not targets:
        print(f"  {C.DIM}No Python files found in lib/, units/, or tests/ to lint.{C.RESET}")
        return

    print(f"\n  {C.BOLD}AST Line-Budget & <aikiss> Manifest Lint (limit: {max_file_lines}L/file, {max_class_lines}L/class):{C.RESET}")
    violations_total = 0
    for py_path in targets:
        rel = str(py_path.relative_to(ROOT))
        src = py_path.read_text(encoding="utf-8")
        try:
            res = ast_context.check_size_limits(
                src,
                rel,
                max_file_lines=max_file_lines,
                max_class_lines=max_class_lines,
            )
            has_manifest = "<aikiss>" in src
            manifest_badge = f"{C.GREEN}manifest:ok{C.RESET}" if has_manifest else f"{C.YELLOW}manifest:missing{C.RESET}"
            if res["passed"]:
                print(f"  {C.GREEN}✓{C.RESET} {rel:<34} ({res['total_lines']:>3}L, {manifest_badge})")
            else:
                violations_total += len(res["violations"])
                reasons = "; ".join(v["directive"] for v in res["violations"])
                print(f"  {C.RED}✗{C.RESET} {rel:<34} ({res['total_lines']:>3}L, {manifest_badge}) -> {C.YELLOW}{reasons}{C.RESET}")
        except SyntaxError as exc:
            violations_total += 1
            print(f"  {C.RED}✗{C.RESET} {rel:<34} SyntaxError line {exc.lineno}: {exc.msg}")

    if violations_total == 0:
        print(f"  {C.GREEN}All {len(targets)} file(s) passed AIKISS AST size limits.{C.RESET}\n")
    else:
        print(f"  {C.YELLOW}{violations_total} AST budget/syntax issue(s) detected.{C.RESET}\n")


def handle_vault(arg: str = "") -> None:
    cfg = load_config()
    vault_dir = get_vault_dir(cfg)
    vault_tool.ensure_vault(vault_dir)

    tokens = arg.strip().split()
    subcmd = tokens[0].lower() if tokens else "tree"
    rest = tokens[1:] if len(tokens) > 1 else []

    if subcmd == "tree":
        print(f"\n{C.DIM}{'─' * 72}{C.RESET}")
        print((vault_dir / "TREE.md").read_text(encoding="utf-8").rstrip())
        print(f"{C.DIM}{'─' * 72}{C.RESET}\n")
    elif subcmd == "search":
        query = " ".join(rest).strip()
        hits = vault_tool.search_vault(vault_dir, query=query, limit=15)
        if not hits:
            print(f"  {C.YELLOW}No matching vault entries found for '{query}'.{C.RESET}")
            return
        print(f"\n  {C.BOLD}Vault Search Results ({len(hits)}):{C.RESET}")
        for h in hits:
            lines_tag = f", {h['line_count']}L" if h.get("line_count") else ""
            print(f"  • {C.CYAN}[{h['kind']}] {h['symbol']}{C.RESET} — {h['bundle']}/{h['file']} ({h['temporal_mode']}{lines_tag})")
            print(f"      sig : {h['signature']}")
            if h.get("purpose"):
                print(f"      desc: {h['purpose']}")
        print()
    elif subcmd == "inspect":
        if not rest:
            print(f"  {C.YELLOW}Usage: vault inspect <bundle> or <bundle>/<unit_id> [--code]{C.RESET}")
            return
        include_code = "--code" in rest
        target_tokens = [t for t in rest if t != "--code"]
        if not target_tokens:
            print(f"  {C.YELLOW}Usage: vault inspect <bundle>/<unit_id> [--code]{C.RESET}")
            return
        output = vault_tool.inspect_target(vault_dir, target_tokens[0], include_code=include_code)
        print(f"\n{C.DIM}{'─' * 72}{C.RESET}")
        print(output.rstrip())
        print(f"{C.DIM}{'─' * 72}{C.RESET}\n")
    elif subcmd == "archive":
        slug = rest[0] if rest else ""
        res = vault_tool.archive_handoff(ROOT, vault_dir, explicit_slug=slug)
        if res.get("status") == "archived":
            print(
                f"  {C.GREEN}✓ Archived {res['bundle']}{C.RESET} "
                f"({res['units_archived']} unit(s), {res['symbols_indexed']} symbol(s) indexed)."
            )
        else:
            print(f"  {C.YELLOW}⚠ {res.get('message', 'Nothing archived.')}{C.RESET}")
    elif subcmd == "rebuild":
        res = vault_tool.rebuild_index(vault_dir)
        print(f"  {C.GREEN}✓ Rebuilt vault index:{C.RESET} {res['bundles']} bundle(s), {res['symbols_indexed']} symbol(s).")
    else:
        print(f"  {C.YELLOW}Vault subcommands: tree | search <query> | inspect <bundle>/<unit> [--code] | archive [slug] | rebuild{C.RESET}")


def handle_request(inline_text: str = "") -> None:
    text = _read_multiline_prompt(inline_text, "Describe what you want to build or research in plain English.")
    if not text:
        return

    print(f"\n  {C.BLUE}▶ Rewriting request into structured brief/goal.md...{C.RESET}", flush=True)
    try:
        md = draft_goal_markdown(text)
    except Exception as exc:
        print(f"  {C.RED}✗ Failed to generate goal.md:{C.RESET} {exc}")
        return

    print(f"\n{C.DIM}{'─' * 72}{C.RESET}")
    print(md.rstrip())
    print(f"{C.DIM}{'─' * 72}{C.RESET}\n")

    if sys.stdin.isatty():
        ans = input(f"  {C.BOLD}Save to brief/goal.md and run now?{C.RESET} [Y(es & run) / s(ave only) / n(discard)]: ").strip().lower()
    else:
        ans = "y"

    if ans not in {"", "y", "yes", "s", "save"}:
        print("  Discarded.")
        return

    state = _load_project_state()
    prev_id = state.get("active_id")
    if prev_id and _workspace_has_project_data():
        saved_prev = save_project_snapshot(prev_id)
        if saved_prev:
            print(f"  {C.DIM}→ Snapshotted previous project ./projects/{saved_prev}/{C.RESET}", flush=True)
    elif not prev_id and _workspace_has_project_data():
        saved_untracked = save_project_snapshot(_new_project_id())
        if saved_untracked:
            print(f"  {C.DIM}→ Snapshotted existing workspace to ./projects/{saved_untracked}/{C.RESET}", flush=True)

    new_pid = _new_project_id()
    now_iso = datetime.now().isoformat(timespec="seconds")
    state = _load_project_state()
    state["active_id"] = new_pid
    state["projects"][new_pid] = {
        "id": new_pid,
        "created_at": now_iso,
        "updated_at": now_iso,
        "status": "in_progress",
        "goal": text[:120],
    }
    _save_project_state(state)

    BRIEF_DIR.mkdir(parents=True, exist_ok=True)
    GOAL_PATH.write_text(md, encoding="utf-8")
    save_project_snapshot(new_pid, mark_status="in_progress")

    if ans in {"", "y", "yes"}:
        print(f"  {C.GREEN}✓ Saved brief/goal.md (project {new_pid}).{C.RESET} Launching clean pipeline run...\n", flush=True)
        _run_script("run.py", ["--hard"])
    else:
        print(f"  {C.GREEN}✓ Saved brief/goal.md (project {new_pid}).{C.RESET} Type {C.BOLD}hardclean{C.RESET} or {C.BOLD}run{C.RESET} whenever ready.")


def handle_continue(inline_text: str = "") -> None:
    if not GOAL_PATH.exists() and not ARCH_PATH.exists() and not HANDOFF_PATH.exists():
        print(f"  {C.YELLOW}⚠ No existing goal.md, ARCH.md, or HANDOFF.md found — routing to 'request' instead.{C.RESET}")
        handle_request(inline_text)
        return

    additions = _read_multiline_prompt(
        inline_text,
        "Describe what you want to add, refine, or extend from the current state & results:",
    )
    if not additions:
        return

    print(f"\n  {C.BLUE}▶ Updating brief/goal.md & evolving ARCH.md from current workspace state...{C.RESET}", flush=True)
    try:
        new_goal, new_arch = draft_continuation_plan(additions)
    except Exception as exc:
        print(f"  {C.RED}✗ Failed to build continuation plan:{C.RESET} {exc}")
        return

    unit_lines = [ln.strip() for ln in new_arch.splitlines() if ln.strip().startswith(("### UNIT:", "- status:"))]
    print(f"\n{C.DIM}{'─' * 72}{C.RESET}")
    print(f"{C.BOLD}Updated brief/goal.md preview:{C.RESET}")
    print(new_goal.rstrip())
    print(f"\n{C.BOLD}Evolved ARCH.md pipeline units:{C.RESET}")
    for ul in unit_lines:
        print(f"  {ul}")
    print(f"{C.DIM}{'─' * 72}{C.RESET}\n")

    if sys.stdin.isatty():
        ans = input(
            f"  {C.BOLD}Apply updates and continue pipeline execution now?{C.RESET} [Y(es & continue) / s(ave only) / n(discard)]: "
        ).strip().lower()
    else:
        ans = "y"

    if ans in {"", "y", "yes"}:
        BRIEF_DIR.mkdir(parents=True, exist_ok=True)
        GOAL_PATH.write_text(new_goal, encoding="utf-8")
        ARCH_PATH.write_text(new_arch, encoding="utf-8")
        save_project_snapshot(mark_status="in_progress")
        print(f"  {C.GREEN}✓ Updated brief/goal.md & ARCH.md.{C.RESET} Continuing loop.py from current state...\n", flush=True)
        _run_script("loop.py")
    elif ans in {"s", "save"}:
        BRIEF_DIR.mkdir(parents=True, exist_ok=True)
        GOAL_PATH.write_text(new_goal, encoding="utf-8")
        ARCH_PATH.write_text(new_arch, encoding="utf-8")
        save_project_snapshot(mark_status="in_progress")
        print(f"  {C.GREEN}✓ Saved updated brief/goal.md & ARCH.md.{C.RESET} Type {C.BOLD}resume{C.RESET} when ready.")
    else:
        print("  Discarded.")


def show_status() -> None:
    load_env_file()
    cfg = load_config()
    exec_cfg = cfg.get("execution", {})
    anna_prov, anna_mod, _, _ = config_loader.resolve_role_config(cfg, "anna")
    coder_prov, coder_mod, _, _ = config_loader.resolve_role_config(cfg, "coder")
    lib_prov, lib_mod, _, _ = config_loader.resolve_role_config(cfg, "librarian")
    vault_dir = get_vault_dir(cfg)
    bundles_dir = vault_dir / "bundles"
    index_path = vault_dir / "INDEX.jsonl"
    pstate = _load_project_state()
    active_id = pstate.get("active_id") or "(none)"

    bundle_cnt = len([d for d in bundles_dir.iterdir() if d.is_dir()]) if bundles_dir.exists() else 0
    symbol_cnt = len([ln for ln in index_path.read_text(encoding="utf-8").splitlines() if ln.strip()]) if index_path.exists() else 0

    print(f"\n  {C.BOLD}Workspace & Routing Status:{C.RESET}")
    print(f"  - Active Project: {active_id}")
    print(
        f"  - Active LLMs   : architect={anna_prov}:{anna_mod} | "
        f"coder={coder_prov}:{coder_mod} | "
        f"librarian={lib_prov}:{lib_mod}"
    )
    print(
        f"  - AST Guardrails: file_limit={exec_cfg.get('max_file_lines', 300)}L | "
        f"class_limit={exec_cfg.get('max_class_lines', 250)}L | "
        f"surgical_patch={exec_cfg.get('surgical_patch_mode', True)}"
    )
    print(f"  - brief/goal.md : {'present (' + str(GOAL_PATH.stat().st_size) + ' bytes)' if GOAL_PATH.exists() else 'missing'}")
    print(f"  - ARCH.md       : {'present' if ARCH_PATH.exists() else 'not generated yet'}")
    print(f"  - HANDOFF.md    : {'present' if HANDOFF_PATH.exists() else 'not generated yet'}")
    print(f"  - vault/        : {bundle_cnt} bundle(s), {symbol_cnt} indexed symbol(s) (scripts/classes/functions)")
    for d in ("lib", "units", "tests", "data", "handoff", "logs"):
        p = ROOT / d
        files = [f.name for f in sorted(p.iterdir()) if f.is_file() and not f.name.startswith(".") and f.name != "__init__.py"] if p.exists() else []
        print(f"  - {d:<13} : {len(files)} file(s)" + (f" ({', '.join(files[:5])}{'...' if len(files) > 5 else ''})" if files else ""))
    print()


def print_menu() -> None:
    print(f"\n  {C.BOLD}Available Commands:{C.RESET}")
    print(f"    {C.CYAN}request{C.RESET} [text]     — Plain-text goal -> active LLM drafts brief/goal.md -> save current & fresh run")
    print(f"    {C.CYAN}continue{C.RESET} [text]    — Evolve existing goal.md, ARCH.md & handoff results with additions -> continue loop")
    print(f"    {C.CYAN}resume{C.RESET}             — Resume loop.py directly from current ARCH.md state without wiping artifacts")
    print(f"    {C.CYAN}save{C.RESET} [id]          — Save current project snapshot into ./projects/ (optionally under [id])")
    print(f"    {C.CYAN}load{C.RESET} <id>          — Save current project to ./projects/ and load <id> into workspace")
    print(f"    {C.CYAN}projects{C.RESET}           — List saved projects in ./projects/ and their status (finished / in_progress)")
    print(f"    {C.CYAN}vault{C.RESET} [cmd]        — Browse code vault (tree | search <q> | inspect <bundle/unit> [--code] | archive | rebuild)")
    print(f"    {C.CYAN}lint{C.RESET}               — Check AST line budgets (<=300L/file, <=250L/class) & <aikiss> headers in lib/units/tests")
    print(f"    {C.CYAN}model{C.RESET} [prov] [mod] — Switch LLM provider/models (configured providers in config.yaml or hybrid)")
    print(f"    {C.CYAN}key{C.RESET} [VAR] [VAL]    — Set/verify API credentials or custom endpoint URLs in .env")
    print(f"    {C.CYAN}run{C.RESET}                — Clean artifacts (keep ARCH.md) and start loop.py")
    print(f"    {C.CYAN}hardclean{C.RESET}          — Wipe everything including ARCH.md (ANNA rebuilds from brief/goal.md)")
    print(f"    {C.CYAN}clean{C.RESET}              — Reset artifacts & unit statuses without starting the loop")
    print(f"    {C.CYAN}status{C.RESET}             — Show active project/models, AST limits, vault stats, and workspace files")
    print(f"    {C.CYAN}mcp{C.RESET} [cmd]          — Live MCP HTTP bridge (start [port] [--no-auth] | stop | status) or stdio")
    print(f"    {C.CYAN}exit{C.RESET}               — Quit CLI\n")


_MCP_HTTP_CTRL = None


def _handle_mcp_command(arg: str) -> None:
    global _MCP_HTTP_CTRL
    tokens = arg.strip().split()
    sub = tokens[0].lower() if tokens else ""
    if not sub:
        os.execv(sys.executable, [sys.executable, str(ROOT / "mcp_server.py")])
    import mcp_http
    if _MCP_HTTP_CTRL is None:
        _MCP_HTTP_CTRL = mcp_http.McpHttpController(on_event=lambda ln: print(f"\n  {C.DIM}{ln}{C.RESET}", flush=True))
    if sub == "start":
        no_auth = "--no-auth" in tokens
        port_toks = [t for t in tokens[1:] if t.isdigit()]
        port = int(port_toks[0]) if port_toks else mcp_http.DEFAULT_PORT
        info = _MCP_HTTP_CTRL.start(port=port, require_auth=not no_auth)
        mcp_http.print_startup_banner(info)
    elif sub == "stop":
        _MCP_HTTP_CTRL.stop()
        print(f"  {C.GREEN}✓ MCP HTTP bridge stopped.{C.RESET}")
    elif sub == "status":
        st = _MCP_HTTP_CTRL.status()
        state = f"{C.GREEN}running{C.RESET}" if st["running"] else f"{C.DIM}stopped{C.RESET}"
        print(f"  MCP HTTP bridge: {state} | {st['url']} | auth={st['auth_required']} | requests={st['requests']}")
        if st["running"] and st["token"]:
            print(f"  Bearer token   : {st['token']}")
    else:
        print(f"  {C.YELLOW}Usage: mcp [start [port] [--no-auth] | stop | status]{C.RESET}")


def _dispatch_command(cmd: str, arg: str) -> bool:
    """Executes a single CLI command. Returns False when the REPL should exit."""
    if cmd in {"exit", "quit", "q"}:
        if _MCP_HTTP_CTRL is not None:
            _MCP_HTTP_CTRL.stop()
        save_project_snapshot()
        return False
    elif cmd in {"help", "?", "-h", "--help"}:
        print_menu()
    elif cmd == "save":
        save_project_handler(arg)
    elif cmd == "load":
        load_project(arg)
    elif cmd == "projects":
        list_projects()
    elif cmd == "vault":
        handle_vault(arg)
    elif cmd in {"lint", "ast"}:
        handle_ast_lint()
    elif cmd == "model":
        handle_model_switch(arg)
    elif cmd == "key":
        configure_credentials(arg)
    elif cmd == "status":
        show_status()
    elif cmd == "mcp":
        _handle_mcp_command(arg)
    elif cmd == "mcp-http":
        os.execv(sys.executable, [sys.executable, str(ROOT / "mcp_http.py"), *arg.split()])
    elif cmd == "clean":
        flag = ["--hard"] if arg.strip() == "--hard" else []
        print(f"  {C.DIM}→ Running clean.py {' '.join(flag)}...{C.RESET}", flush=True)
        _run_script("clean.py", flag)
    elif cmd == "hardclean":
        print(f"  {C.DIM}→ Running clean.py --hard...{C.RESET}", flush=True)
        _run_script("clean.py", ["--hard"])
    elif cmd == "run":
        flag = ["--hard"] if arg.strip() == "--hard" else []
        print(f"  {C.DIM}→ Launching run.py {' '.join(flag)}...{C.RESET}", flush=True)
        _run_script("run.py", flag)
        save_project_snapshot()
    elif cmd == "resume":
        print(f"  {C.DIM}→ Resuming loop.py from current ARCH.md state...{C.RESET}", flush=True)
        _run_script("loop.py")
        save_project_snapshot()
    elif cmd in {"request", "cmd"}:
        handle_request(arg)
    elif cmd == "continue":
        handle_continue(arg)
    else:
        print(f"  {C.YELLOW}Unknown command '{cmd}'. Type 'help' to see available commands.{C.RESET}")
    return True


def main() -> None:
    load_env_file()

    if len(sys.argv) > 1:
        cmd = sys.argv[1].lower()
        arg = " ".join(sys.argv[2:])
        _dispatch_command(cmd, arg)
        return

    print(f"\n{C.BOLD}{C.CYAN}[AIKISS: WORKSPACE]{C.RESET} Starting CLI...", flush=True)
    print(f"\n{C.BOLD}{C.CYAN}╔══════════════════════════════════════════════════════════════════════╗{C.RESET}")
    print(f"{C.BOLD}{C.CYAN}║         AIKISS: WORKSPACE by Milan Kazarka — INTERACTIVE CLI         ║{C.RESET}")
    print(f"{C.BOLD}{C.CYAN}╚══════════════════════════════════════════════════════════════════════╝{C.RESET}\n", flush=True)

    cfg = load_config()
    all_ok, statuses = _check_configured_providers(cfg)
    if all_ok:
        for prov, mod, _, msg in statuses:
            print(f"  {C.GREEN}✓ {prov}{C.RESET} ({mod}) — {msg}", flush=True)
    elif sys.stdin.isatty():
        for prov, mod, ok, msg in statuses:
            if ok:
                print(f"  {C.GREEN}✓ {prov}{C.RESET} ({mod}) — {msg}", flush=True)
            else:
                print(f"  {C.YELLOW}⚠ {prov}{C.RESET} ({mod}) — {msg}", flush=True)
        _interactive_provider_setup(cfg, allow_skip=True)
    else:
        verify_active_providers(prompt_if_missing=False, cfg=cfg)

    print_menu()

    while True:
        try:
            raw = input(f"{C.BOLD}AIKISS: WORKSPACE>{C.RESET} ").strip()
        except (EOFError, KeyboardInterrupt):
            save_project_snapshot()
            print("\nExiting AIKISS: WORKSPACE CLI.")
            break

        if not raw:
            continue

        parts = raw.split(maxsplit=1)
        if not _dispatch_command(parts[0].lower(), parts[1] if len(parts) > 1 else ""):
            break


if __name__ == "__main__":
    main()