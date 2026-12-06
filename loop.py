#!/usr/bin/env python3
"""
<aikiss>
{
  "unit_id": "loop",
  "purpose": "Sequential blackboard execution engine, AST size gate across lib/ and units/, surgical fault localizer, manifest-only cross-unit escalation, deterministic test runner, and vault orchestrator.",
  "temporal_mode": "full_sample",
  "inputs": {
    "blackboard": "brief/*, config.yaml, PRIMER.md, PLAYBOOK.md, ARCH.md, RESEARCH_LOG.md, vault/*"
  },
  "outputs": {
    "artifacts": "lib/*, units/*, tests/*, data/*, handoff/*, logs/*, VAULT_SHORTLIST.md, vault/bundles/*"
  }
}
</aikiss>
"""
# alphabox by Milan Kazarka
# Author: Milan Kazarka (https://www.linkedin.com/in/milankazarka/ | milan.kazarka.office@gmail.com)
# Architecture: AIKISS (https://aikiss.dev)
from __future__ import annotations

import json
import os
import re
import selectors
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

import api
import ast_context
import vault_tool

ROOT = Path(__file__).resolve().parent
ENV_PATH = ROOT / ".env"
CONFIG_PATH = ROOT / "config.yaml"
PRIMER_PATH = ROOT / "PRIMER.md"
PLAYBOOK_PATH = ROOT / "PLAYBOOK.md"
ARCH_PATH = ROOT / "ARCH.md"
RESEARCH_LOG_PATH = ROOT / "RESEARCH_LOG.md"
SHORTLIST_PATH = ROOT / "VAULT_SHORTLIST.md"
BRIEF_DIR = ROOT / "brief"
DATA_DIR = ROOT / "data"
LIB_DIR = ROOT / "lib"
UNITS_DIR = ROOT / "units"
TESTS_DIR = ROOT / "tests"
HANDOFF_DIR = ROOT / "handoff"
HANDOFF_PATH = HANDOFF_DIR / "HANDOFF.md"
LOGS_DIR = ROOT / "logs"
PROJECT_STATE_PATH = ROOT / ".alphabox_projects.json"


class C:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    CYAN = "\033[36m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    RED = "\033[31m"
    BLUE = "\033[34m"


def load_env_file() -> None:
    if not ENV_PATH.exists():
        return
    for raw_line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        return {
            "roles": {
                "default": {"provider": "gemini", "model": "gemini-4-hydrogen", "thinking": "high"},
                "anna": {"provider": "gemini", "model": "gemini-4-hydrogen", "thinking": "high"},
                "librarian": {"provider": "gemini", "model": "gemini-4-hydrogen", "thinking": "low"},
                "po": {"provider": "gemini", "model": "gemini-4-hydrogen", "thinking": "low"},
                "coder": {"provider": "gemini", "model": "gemini-4-hydrogen", "thinking": "low"},
                "qa": {"provider": "gemini", "model": "gemini-4-hydrogen", "thinking": "high"},
                "researcher": {"provider": "gemini", "model": "gemini-4-hydrogen", "thinking": "high"},
            },
            "escalation_target": {"provider": "gemini", "model": "gemini-4-hydrogen", "thinking": "medium"},
            "execution": {
                "max_iterations": 25,
                "max_unit_retries": 7,
                "auto_escalate_attempt": 4,
                "max_file_lines": 300,
                "max_file_lines_grace": 35,
                "max_class_lines": 250,
                "surgical_patch_mode": True,
            },
            "vault": {"enabled": True, "dir": "vault", "auto_archive_on_complete": True, "max_shortlist_items": 8},
        }
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _mark_active_project_finished() -> None:
    if not PROJECT_STATE_PATH.exists():
        return
    try:
        state = json.loads(PROJECT_STATE_PATH.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            return
        active_id = state.get("active_id")
        projects = state.setdefault("projects", {})
        if active_id and active_id in projects and isinstance(projects[active_id], dict):
            projects[active_id]["status"] = "finished"
            projects[active_id]["updated_at"] = datetime.now().isoformat(timespec="seconds")
            PROJECT_STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except Exception:
        pass


def get_vault_dir(cfg: dict[str, Any]) -> Path:
    v_rel = cfg.get("vault", {}).get("dir", "vault")
    p = Path(v_rel)
    return p if p.is_absolute() else (ROOT / p).resolve()


def is_vault_enabled(cfg: dict[str, Any]) -> bool:
    return bool(cfg.get("vault", {}).get("enabled", True))


def get_role_model(cfg: dict[str, Any], role: str, attempt: int = 1) -> tuple[str, str, str]:
    exec_cfg = cfg.get("execution", {})
    auto_esc = int(exec_cfg.get("auto_escalate_attempt", 4))
    if attempt >= auto_esc and cfg.get("escalation_target"):
        esc = cfg["escalation_target"]
        return esc.get("provider", "gemini"), esc.get("model", "gemini-4-hydrogen"), esc.get("thinking", "high")

    roles = cfg.get("roles", {})
    r_cfg = roles.get(role) or roles.get("default") or {}
    return (
        r_cfg.get("provider", "gemini"),
        r_cfg.get("model", "gemini-4-hydrogen"),
        r_cfg.get("thinking", "high"),
    )


def log_trace(step_label: str, role: str, prompt: str, response: str) -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_label = re.sub(r"[^a-zA-Z0-9_-]+", "_", step_label).strip("_")
    log_file = LOGS_DIR / f"{ts}_{role}_{safe_label}.log"
    payload = (
        f"=== ROLE: {role} | STEP: {step_label} | TIME: {ts} ===\n\n"
        f"--- PROMPT ---\n{prompt}\n\n"
        f"--- RESPONSE ---\n{response}\n"
    )
    log_file.write_text(payload, encoding="utf-8")


def _sync_python_header_safe(target: Path, unit_id_hint: str | None = None) -> None:
    """Refreshes <aikiss> AST symbol metadata in a Python file without failing on syntax errors."""
    if target.suffix != ".py" or not target.exists():
        return
    try:
        src = target.read_text(encoding="utf-8")
        extra = {"unit_id": unit_id_hint} if unit_id_hint else None
        synced = ast_context.sync_manifest_header(src, extra_meta=extra)
        if synced != src:
            target.write_text(synced, encoding="utf-8")
    except SyntaxError:
        pass


def extract_and_write_files(
    response_text: str,
    allowed_prefixes: tuple[str, ...] | None = None,
    ignored_out: list[str] | None = None,
) -> list[str]:
    """Extracts ```file:<rel_path> ... ``` blocks, writes safely inside ROOT, and syncs <aikiss> headers."""
    written: list[str] = []
    pattern = re.compile(r"```file:([^\n]+)\n(.*?)```", re.DOTALL)
    root_resolved = ROOT.resolve()
    lib_resolved = LIB_DIR.resolve()

    for match in pattern.finditer(response_text):
        rel_str = match.group(1).strip()
        content = match.group(2)
        if allowed_prefixes and not any(rel_str == p or rel_str.startswith(p) for p in allowed_prefixes):
            if ignored_out is not None:
                ignored_out.append(rel_str)
            print(f"  {C.YELLOW}⚠ Ignored disallowed file target from agent: {rel_str}{C.RESET}", flush=True)
            continue

        target = (ROOT / rel_str).resolve()
        if not target.is_relative_to(root_resolved):
            print(f"  {C.RED}✗ Blocked path traversal attempt: {rel_str}{C.RESET}", flush=True)
            continue

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content.rstrip() + "\n", encoding="utf-8")
        if target.is_relative_to(lib_resolved) and target.name != "__init__.py":
            (LIB_DIR / "__init__.py").touch(exist_ok=True)
        _sync_python_header_safe(target, unit_id_hint=target.stem if target.suffix == ".py" else None)
        written.append(rel_str)
        print(f"  {C.GREEN}✓ Wrote {rel_str}{C.RESET}", flush=True)

    return written


def apply_symbol_patches(response_text: str, allowed_prefixes: tuple[str, ...] | None = None) -> list[str]:
    """Applies ```patch:<rel_path>::<symbol> ... ``` blocks via AST symbol splicing."""
    patched_targets: list[str] = []
    pattern = re.compile(r"```patch:([^\n:]+)::([^\n]+)\n(.*?)```", re.DOTALL)
    root_resolved = ROOT.resolve()

    for match in pattern.finditer(response_text):
        rel_str = match.group(1).strip()
        symbol_name = match.group(2).strip()
        new_code = match.group(3)

        if allowed_prefixes and not any(rel_str == p or rel_str.startswith(p) for p in allowed_prefixes):
            print(f"  {C.YELLOW}⚠ Ignored disallowed patch target: {rel_str}::{symbol_name}{C.RESET}", flush=True)
            continue

        target = (ROOT / rel_str).resolve()
        if not target.is_relative_to(root_resolved) or not target.exists():
            print(f"  {C.RED}✗ Invalid or missing patch target: {rel_str}::{symbol_name}{C.RESET}", flush=True)
            continue

        try:
            src = target.read_text(encoding="utf-8")
            updated = ast_context.patch_symbol(src, symbol_name, new_code)
            target.write_text(updated, encoding="utf-8")
            patched_targets.append(f"{rel_str}::{symbol_name}")
            print(f"  {C.GREEN}✓ Patched {rel_str}::{symbol_name} (AST verified){C.RESET}", flush=True)
        except Exception as exc:
            print(f"  {C.YELLOW}⚠ Failed AST patch on {rel_str}::{symbol_name}: {exc}{C.RESET}", flush=True)

    return patched_targets


def read_brief_context() -> str:
    if not BRIEF_DIR.exists():
        return "(no brief/ directory found)"
    parts: list[str] = []
    for f in sorted(BRIEF_DIR.iterdir()):
        if f.name.startswith(".") or not f.is_file():
            continue
        if f.suffix in {".md", ".txt", ".yaml", ".yml", ".json"}:
            parts.append(f"### File: brief/{f.name}\n{f.read_text(encoding='utf-8', errors='replace')[:8000]}")
        else:
            parts.append(f"### Dataset: brief/{f.name} ({f.stat().st_size:,} bytes)")
    return "\n\n".join(parts) if parts else "(brief/ is empty)"


def detect_execution_mode() -> str:
    if BRIEF_DIR.exists():
        for f in sorted(BRIEF_DIR.iterdir()):
            if f.is_file() and f.suffix in {".md", ".txt"}:
                txt = f.read_text(encoding="utf-8", errors="replace")
                if re.search(r"(?im)^\s*Mode\s*:\s*RESEARCH\b", txt):
                    return "RESEARCH"
    return "BUILD"


def parse_arch_units(arch_text: str) -> list[dict[str, Any]]:
    blocks = re.split(r"(?m)^###\s+UNIT:\s*", arch_text)
    units: list[dict[str, Any]] = []
    for blk in blocks[1:]:
        lines = blk.strip().splitlines()
        if not lines:
            continue
        unit_id = lines[0].strip()
        meta: dict[str, Any] = {"unit_id": unit_id, "raw_block": "### UNIT: " + blk.strip()}
        for ln in lines[1:]:
            m = re.match(r"^\s*-\s*([a-zA-Z0-9_]+)\s*:\s*(.+)$", ln)
            if m:
                meta[m.group(1).strip().lower()] = m.group(2).strip()
        units.append(meta)
    return units


def _declared_handoff_py_outputs(unit: dict[str, Any]) -> list[str]:
    """Returns declared handoff/*.py artifact paths for a unit (excluding HANDOFF.md)."""
    raw_out = unit.get("output", "").strip()
    if not raw_out or raw_out.lower() in {"none", "n/a", "-"}:
        return []
    root_resolved = ROOT.resolve()
    paths: list[str] = []
    for item in raw_out.split(","):
        rel = item.strip()
        if rel.startswith("handoff/") and rel.endswith(".py") and rel != "handoff/HANDOFF.md":
            target = (ROOT / rel).resolve()
            if target.is_relative_to(root_resolved):
                paths.append(rel)
    return paths


def update_unit_in_arch(unit_id: str, updates: dict[str, str]) -> None:
    if not ARCH_PATH.exists():
        return
    text = ARCH_PATH.read_text(encoding="utf-8")
    pattern = re.compile(rf"(?ms)(^###\s+UNIT:\s*{re.escape(unit_id)}\s*\n)(.*?)(?=^###\s+UNIT:|\Z)")

    def _repl(match: re.Match[str]) -> str:
        header = match.group(1)
        body = match.group(2)
        body_lines = body.splitlines()
        remaining = dict(updates)
        new_lines: list[str] = []

        for ln in body_lines:
            m = re.match(r"^(\s*-\s*)([a-zA-Z0-9_]+)(\s*:\s*)(.+)$", ln)
            if m and m.group(2).lower() in remaining:
                key = m.group(2).lower()
                val = remaining.pop(key)
                new_lines.append(f"{m.group(1)}{key}{m.group(3)}{val}")
            else:
                new_lines.append(ln)

        for key, val in remaining.items():
            new_lines.append(f"- {key}: {val}")

        return header + "\n".join(new_lines).rstrip() + "\n\n"

    updated = pattern.sub(_repl, text, count=1)
    ARCH_PATH.write_text(updated, encoding="utf-8")


def get_lib_manifests_summary() -> str:
    """Returns compact <aikiss> JSON headers for shared modules in lib/."""
    if not LIB_DIR.exists():
        return ""
    snips: list[str] = []
    for py_file in sorted(LIB_DIR.glob("*.py")):
        if py_file.name == "__init__.py":
            continue
        try:
            manifest = ast_context.extract_manifest(py_file.read_text(encoding="utf-8"))
            snips.append(f"- `lib/{py_file.name}`: `{json.dumps(manifest, separators=(',', ':'))}`")
        except Exception:
            continue
    return "\n".join(snips)


def get_upstream_manifests_summary(exclude_uid: str) -> str:
    """Returns compact <aikiss> JSON headers of lib/ modules and other units without full source."""
    snips: list[str] = []
    lib_summary = get_lib_manifests_summary()
    if lib_summary:
        snips.append(lib_summary)
    if UNITS_DIR.exists():
        for py_file in sorted(UNITS_DIR.glob("*.py")):
            if py_file.stem == exclude_uid:
                continue
            try:
                manifest = ast_context.extract_manifest(py_file.read_text(encoding="utf-8"))
                snips.append(f"- `units/{py_file.name}`: `{json.dumps(manifest, separators=(',', ':'))}`")
            except Exception:
                continue
    return "\n".join(snips)


def parse_qa_fault_symbols(qa_resp: str) -> list[str]:
    """Extracts FAULT_SYMBOLS: [...] or comma-separated symbols from QA rejection response."""
    m = re.search(r"(?im)^[\s*-]*FAULT_SYMBOLS[\s*]*:\s*(.+)$", qa_resp)
    if not m:
        return []
    raw = m.group(1).strip().strip("*`").strip()
    if not raw or raw.lower() in {"none", "n/a", "null"}:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(x).strip() for x in parsed if str(x).strip() and str(x).strip().lower() != "none"]
    except Exception:
        pass
    cleaned = [s.strip().strip("\"'`*") for s in raw.strip("[]").split(",")]
    return [s for s in cleaned if s and s.lower() != "none"]


def invoke_agent(
    cfg: dict[str, Any],
    role: str,
    step_label: str,
    user_prompt: str,
    attempt: int = 1,
    timeout_s: int = 300,
) -> str:
    provider, model, thinking = get_role_model(cfg, role, attempt=attempt)
    primer = PRIMER_PATH.read_text(encoding="utf-8") if PRIMER_PATH.exists() else ""
    system_prompt = (
        f"You are `{role.upper()}` operating inside the `alphabox` AIKISS multi-agent runtime.\n"
        f"Follow PRIMER.md strictly. Use ```file:<relative_path>``` for new/full files or ```patch:<relative_path>::<symbol>``` for localized edits.\n\n"
        f"## PRIMER.md\n{primer}"
    )

    print(
        f"  {C.CYAN}▶ [{role.upper()}]{C.RESET} {step_label} "
        f"{C.DIM}({provider}:{model}, thinking={thinking}, attempt={attempt}){C.RESET}",
        flush=True,
    )
    resp, _ = api.call_model(provider, model, system_prompt, user_prompt, thinking=thinking, timeout_s=timeout_s)
    log_trace(step_label, role, user_prompt, resp)
    return resp


def stream_subprocess(cmd: list[str], cwd: Path | None = None) -> tuple[int, list[str], list[str]]:
    """Runs a subprocess with ROOT on PYTHONPATH while streaming stdout & stderr live to console."""
    work_dir = cwd if cwd is not None else ROOT
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{ROOT}{os.pathsep}{existing_pp}" if existing_pp else str(ROOT)

    proc = subprocess.Popen(
        cmd,
        cwd=str(work_dir),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    stdout_lines: list[str] = []
    stderr_lines: list[str] = []

    assert proc.stdout is not None and proc.stderr is not None
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ, data="stdout")
    sel.register(proc.stderr, selectors.EVENT_READ, data="stderr")

    open_streams = 2
    while open_streams > 0:
        for key, _ in sel.select():
            line = key.fileobj.readline()
            if not line:
                sel.unregister(key.fileobj)
                open_streams -= 1
                continue
            clean = line.rstrip("\n")
            if key.data == "stdout":
                stdout_lines.append(clean)
                print(f"    {C.DIM}[out]{C.RESET} {clean}", flush=True)
            else:
                stderr_lines.append(clean)
                print(f"    {C.DIM}[err]{C.RESET} {clean}", flush=True)

    rc = proc.wait()
    sel.close()
    return rc, stdout_lines, stderr_lines


def run_pre_anna_librarian(cfg: dict[str, Any], vault_dir: Path) -> None:
    """Queries vault/TREE.md + SPEC.md before Anna designs ARCH.md to surface reusable scripts, modules & classes."""
    if not is_vault_enabled(cfg) or SHORTLIST_PATH.exists():
        return
    vault_tool.ensure_vault(vault_dir)
    index_path = vault_dir / "INDEX.jsonl"
    if not index_path.exists() or not index_path.read_text(encoding="utf-8").strip():
        return

    brief_ctx = read_brief_context()
    tree_md = (vault_dir / "TREE.md").read_text(encoding="utf-8")
    max_items = int(cfg.get("vault", {}).get("max_shortlist_items", 8))

    hits = vault_tool.search_vault(vault_dir, query=brief_ctx[:1500], limit=max_items)
    seen_targets: set[str] = set()
    spec_snippets: list[str] = []
    for h in hits:
        layer_prefix = "lib/" if h.get("file", "").startswith("lib/") else ""
        target = f"{h['bundle']}/{layer_prefix}{h['unit_id']}"
        if target in seen_targets:
            continue
        seen_targets.add(target)
        spec_snippets.append(f"### Candidate `{target}`\n{vault_tool.inspect_target(vault_dir, target, include_code=False)}")

    user_prompt = (
        "## TASK: PRE-BUILD VAULT CAPABILITY DISCOVERY\n"
        "Inspect the user brief, `vault/TREE.md`, and candidate `SPEC.md` entries below.\n"
        "If any existing verified units, `lib/` modules, classes, or functions can be reused (`exact_copy`, `adapt_schema`, or `borrow_class`), "
        "emit ```file:VAULT_SHORTLIST.md``` summarizing the exact `vault_ref` paths, schemas, classes, and adaptation notes.\n"
        "If nothing in the vault is relevant, output `STATUS: NO_OP`.\n\n"
        f"## BRIEF CONTEXT\n{brief_ctx}\n\n"
        f"## VAULT CAPABILITY TREE (vault/TREE.md)\n{tree_md}\n\n"
        f"## CANDIDATE UNIT & MODULE SPECS\n" + ("\n\n".join(spec_snippets) if spec_snippets else "(none)")
    )

    resp = invoke_agent(cfg, "librarian", "pre_build_discovery", user_prompt)
    if "STATUS: NO_OP" in resp and "```file:VAULT_SHORTLIST.md" not in resp:
        print(f"  {C.DIM}→ Librarian: no matching vault capabilities (NO_OP).{C.RESET}", flush=True)
        return
    extract_and_write_files(resp, allowed_prefixes=("VAULT_SHORTLIST.md",))


def get_vault_context_for_unit(unit: dict[str, Any], vault_dir: Path, include_code: bool = False) -> str:
    vault_ref = unit.get("vault_ref", "").strip()
    if not vault_ref:
        return ""
    details = vault_tool.inspect_target(vault_dir, vault_ref, include_code=include_code)
    return (
        f"## REFERENCED VAULT ARTIFACT (`{vault_ref}`)\n"
        f"- reuse_mode: {unit.get('reuse_mode', 'adapt_schema')}\n"
        f"- adaptation_notes: {unit.get('adaptation_notes', 'Verify schema compatibility.')}\n\n"
        f"{details}"
    )


def _save_failure_traceback(unit_id: str, raw_tb: str) -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    (LOGS_DIR / f"last_failure_{unit_id}.log").write_text(raw_tb, encoding="utf-8")


def _compute_file_grace_lines(exec_cfg: dict[str, Any], max_file_lines: int) -> int:
    """Computes economic split grace band (default: max(35, 12% of max_file_lines))."""
    if "max_file_lines_grace" in exec_cfg and exec_cfg["max_file_lines_grace"] is not None:
        return max(0, int(exec_cfg["max_file_lines_grace"]))
    return max(35, int(max_file_lines * 0.12))


def _check_python_files_ast_gate(
    unit_id: str,
    files_to_check: list[tuple[Path, str]],
    max_file_lines: int,
    max_class_lines: int,
    grace_lines: int = 35,
) -> bool:
    """Syncs <aikiss> headers and checks line budgets across unit, lib, and handoff .py files."""
    violations_all: list[str] = []
    for py_path, hint in files_to_check:
        if py_path.suffix != ".py" or not py_path.exists():
            continue
        rel = str(py_path.relative_to(ROOT))
        try:
            _sync_python_header_safe(py_path, unit_id_hint=hint)
            size_res = ast_context.check_size_limits(
                py_path.read_text(encoding="utf-8"),
                rel,
                max_file_lines=max_file_lines,
                max_class_lines=max_class_lines,
                grace_lines=grace_lines,
            )
        except SyntaxError as syn_err:
            err_msg = f"SyntaxError in {rel} line {syn_err.lineno}: {syn_err.msg}"
            print(f"  {C.RED}✗ {err_msg}{C.RESET}", flush=True)
            update_unit_in_arch(unit_id, {"status": "failed_test", "last_error": err_msg})
            return False

        if not size_res["passed"]:
            for v in size_res["violations"]:
                violations_all.append(v["directive"])
        elif size_res.get("soft_overage", 0) > 0:
            print(
                f"  {C.DIM}→ [AST-WARN] {rel}: {size_res['effective_lines']} code lines "
                f"(+{size_res['soft_overage']}L within {grace_lines}L grace band) — accepting without split retry.{C.RESET}",
                flush=True,
            )

    if violations_all:
        directives = "; ".join(violations_all)
        print(f"  {C.YELLOW}⚠ [AST-GATE] {unit_id} exceeded line budget -> needs_split: {directives}{C.RESET}", flush=True)
        update_unit_in_arch(
            unit_id,
            {"status": "needs_split", "last_error": f"AST_SIZE_LIMIT: {directives}", "fault_symbols": "none"},
        )
        return False

    return True


def run_unit_test_and_exec(unit: dict[str, Any], cfg: dict[str, Any]) -> None:
    """Enforces AST line limits on units/ and lib/, executes pytest -v and unit CLI, and validates JSON telemetry."""
    unit_id = unit["unit_id"]
    unit_files = sorted(UNITS_DIR.glob(f"{unit_id}.*")) if UNITS_DIR.exists() else []
    test_files = sorted(TESTS_DIR.glob(f"test_{unit_id}.*")) if TESTS_DIR.exists() else []

    if not unit_files:
        update_unit_in_arch(unit_id, {"status": "failed_test", "last_error": f"Missing unit file units/{unit_id}.*"})
        return
    if not test_files:
        update_unit_in_arch(unit_id, {"status": "failed_test", "last_error": f"Missing test file tests/test_{unit_id}.*"})
        return

    unit_file = unit_files[0]
    test_file = test_files[0]

    # Zero-token AST syntax & line-budget gate across unit + shared lib/ + declared handoff .py modules
    exec_cfg = cfg.get("execution", {})
    max_file_lines = int(exec_cfg.get("max_file_lines", 300))
    max_class_lines = int(exec_cfg.get("max_class_lines", 250))
    grace_lines = _compute_file_grace_lines(exec_cfg, max_file_lines)

    gate_targets: list[tuple[Path, str]] = [(unit_file, unit_id)]
    if LIB_DIR.exists():
        for lib_py in sorted(LIB_DIR.glob("*.py")):
            if lib_py.name != "__init__.py":
                gate_targets.append((lib_py, lib_py.stem))
    for h_rel in _declared_handoff_py_outputs(unit):
        h_path = ROOT / h_rel
        if h_path.exists():
            gate_targets.append((h_path, h_path.stem))

    if not _check_python_files_ast_gate(unit_id, gate_targets, max_file_lines, max_class_lines, grace_lines=grace_lines):
        return

    if test_file.suffix == ".py":
        _sync_python_header_safe(test_file, unit_id_hint=f"test_{unit_id}")

    print(f"  {C.BLUE}▶ [RUNNER]{C.RESET} Running pytest on {test_file.relative_to(ROOT)}...", flush=True)
    rc_test, test_out, test_err = stream_subprocess([sys.executable, "-m", "pytest", "-v", str(test_file)])
    if rc_test != 0:
        raw_tb = "\n".join(test_out + test_err)
        _save_failure_traceback(unit_id, raw_tb)
        diag = "\n".join((test_out + test_err)[-30:])
        diag_one_line = " | ".join(ln.strip() for ln in diag.splitlines() if ln.strip())[:900]
        print(f"  {C.RED}✗ pytest failed for {unit_id}{C.RESET}", flush=True)
        update_unit_in_arch(
            unit_id,
            {"status": "failed_test", "last_error": f"pytest failed: {diag_one_line}", "fault_symbols": "none"},
        )
        return

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    HANDOFF_DIR.mkdir(parents=True, exist_ok=True)

    cmd = [sys.executable, str(unit_file)] if unit_file.suffix == ".py" else [str(unit_file)]
    raw_in = unit.get("input", "").strip()
    raw_out = unit.get("output", "").strip()
    if raw_in and raw_in.lower() not in {"none", "n/a", "-"}:
        primary_in = raw_in.split(",")[0].strip()
        if primary_in.startswith("handoff/") and not (ROOT / primary_in).exists():
            data_fallback = DATA_DIR / Path(primary_in).name
            if data_fallback.exists():
                (ROOT / primary_in).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(data_fallback, ROOT / primary_in)
        cmd.extend(["--input", primary_in])
    if raw_out and raw_out.lower() not in {"none", "n/a", "-"}:
        primary_out = raw_out.split(",")[0].strip()
        (ROOT / primary_out).parent.mkdir(parents=True, exist_ok=True)
        cmd.extend(["--output", primary_out])

    print(f"  {C.BLUE}▶ [RUNNER]{C.RESET} Executing {' '.join(cmd)}...", flush=True)
    rc_run, run_out, run_err = stream_subprocess(cmd)
    if rc_run != 0:
        raw_tb = "\n".join(run_err + run_out)
        _save_failure_traceback(unit_id, raw_tb)
        diag = "\n".join((run_err + run_out)[-30:])
        diag_one_line = " | ".join(ln.strip() for ln in diag.splitlines() if ln.strip())[:900]
        print(f"  {C.RED}✗ CLI execution failed for {unit_id}{C.RESET}", flush=True)
        update_unit_in_arch(
            unit_id,
            {"status": "failed_test", "last_error": f"CLI exit {rc_run}: {diag_one_line}", "fault_symbols": "none"},
        )
        return

    non_empty_out = [ln.strip() for ln in run_out if ln.strip()]
    if not non_empty_out:
        update_unit_in_arch(unit_id, {"status": "failed_test", "last_error": "Unit emitted empty stdout (expected JSON telemetry)."})
        return

    last_line = non_empty_out[-1]
    try:
        telemetry_obj = json.loads(last_line)
        if not isinstance(telemetry_obj, dict):
            raise ValueError("Final stdout JSON must be an object.")
    except Exception as exc:
        print(f"  {C.RED}✗ Invalid JSON stdout telemetry for {unit_id}: {exc}{C.RESET}", flush=True)
        update_unit_in_arch(
            unit_id,
            {"status": "failed_test", "last_error": f"Invalid stdout JSON ({exc}): {last_line[:300]}"},
        )
        return

    if raw_out and raw_out.lower() not in {"none", "n/a", "-"}:
        primary_out_path = ROOT / raw_out.split(",")[0].strip()
        if not primary_out_path.exists():
            update_unit_in_arch(
                unit_id,
                {"status": "failed_test", "last_error": f"Declared output file missing: {primary_out_path.relative_to(ROOT)}"},
            )
            return

    print(f"  {C.GREEN}✓ {unit_id} passed AST gate, pytest + CLI execution.{C.RESET}", flush=True)
    update_unit_in_arch(
        unit_id,
        {
            "status": "ready_for_qa",
            "telemetry": json.dumps(telemetry_obj, ensure_ascii=False),
            "last_error": "none",
            "fault_symbols": "none",
        },
    )


def run_post_handoff_vault_curation(cfg: dict[str, Any], vault_dir: Path) -> None:
    """Archives verified units, lib/ modules & tests into vault/bundles/ and invokes Librarian to curate TREE.md."""
    if not is_vault_enabled(cfg) or not cfg.get("vault", {}).get("auto_archive_on_complete", True):
        return

    print(f"\n  {C.BLUE}▶ [VAULT]{C.RESET} Archiving verified units, lib/ modules, tests & AST specs...", flush=True)
    res = vault_tool.archive_handoff(ROOT, vault_dir)
    if res.get("status") != "archived":
        print(f"  {C.YELLOW}⚠ Vault archive skipped: {res.get('message', 'no units')}{C.RESET}", flush=True)
        return

    bundle_name = res["bundle"]
    lib_cnt = res.get("lib_modules_archived", 0)
    print(
        f"  {C.GREEN}✓ Archived bundle {bundle_name}{C.RESET} "
        f"({res['units_archived']} unit(s), {lib_cnt} lib module(s), {res['symbols_indexed']} symbol(s) indexed).",
        flush=True,
    )

    bundle_spec_path = vault_dir / "bundles" / bundle_name / "SPEC.md"
    tree_path = vault_dir / "TREE.md"
    if not bundle_spec_path.exists() or not tree_path.exists():
        return

    spec_md = bundle_spec_path.read_text(encoding="utf-8")
    tree_md = tree_path.read_text(encoding="utf-8")

    user_prompt = (
        "## TASK: POST-HANDOFF VAULT TREE CURATION\n"
        "A new verified bundle was just archived into the vault and appended under `## uncategorized/` in `vault/TREE.md`.\n"
        "1. Move each new entry from `## uncategorized/` into its proper domain section (`data_ingestion/`, "
        "`feature_engineering/`, `modeling_and_signals/`, `evaluation_and_backtest/`, `diagnostics_and_reporting/`).\n"
        "2. Refine each entry's `summary:` line to be crisp and specific.\n"
        "3. If a new unit/module supersedes or duplicates an older entry in `vault/TREE.md`, keep the older entry for historical "
        "reference but append `[deprecated: superseded by <bundle>/<path>]` to its heading line.\n"
        "4. Emit the complete updated file as ```file:vault/TREE.md```.\n\n"
        f"## NEW BUNDLE SPEC ({bundle_name}/SPEC.md)\n{spec_md}\n\n"
        f"## CURRENT vault/TREE.md\n{tree_md}"
    )

    resp = invoke_agent(cfg, "librarian", f"curate_tree_{bundle_name}", user_prompt)
    extract_and_write_files(resp, allowed_prefixes=("vault/TREE.md",))


def _build_surgical_coder_context(
    target: dict[str, Any],
    unit_file: Path,
    test_file: Path | None,
    surgical_enabled: bool,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], dict[str, Any] | None]:
    """Localizes failed_test or qa_rejected failures across units/<uid>.py, lib/*.py, handoff/*.py, and tests/test_<uid>.py."""
    status = target.get("status", "").lower()
    uid = target["unit_id"]
    if not surgical_enabled or status not in {"failed_test", "qa_rejected"} or not unit_file.exists():
        return None, [], None

    tb_file = LOGS_DIR / f"last_failure_{uid}.log"
    raw_tb = tb_file.read_text(encoding="utf-8") if tb_file.exists() else target.get("last_error", "")
    raw_faults = target.get("fault_symbols", "none")
    fault_syms = (
        [s.strip() for s in raw_faults.split(",") if s.strip() and s.strip().lower() != "none"]
        if raw_faults and raw_faults.lower() != "none"
        else []
    )

    unit_faults = [s for s in fault_syms if not s.startswith(("tests/", "lib/", "handoff/"))]
    aux_faults = [s for s in fault_syms if s.startswith(("lib/", "handoff/"))]
    test_faults = [s for s in fault_syms if s.startswith("tests/")]

    try:
        u_src = unit_file.read_text(encoding="utf-8")
        u_loc = ast_context.localize_failure(
            u_src,
            str(unit_file.relative_to(ROOT)),
            traceback_text=raw_tb,
            fault_symbols=unit_faults or None,
        )
    except Exception:
        u_loc = None

    aux_locs: list[dict[str, Any]] = []
    aux_by_file: dict[str, list[str]] = {}
    for af in aux_faults:
        f_part = af.split("::", 1)[0].strip()
        aux_by_file.setdefault(f_part, []).append(af)

    aux_candidates: list[tuple[str, Path]] = []
    if LIB_DIR.exists():
        for lib_py in sorted(LIB_DIR.glob("*.py")):
            if lib_py.name != "__init__.py":
                aux_candidates.append((f"lib/{lib_py.name}", lib_py))
    for h_rel in _declared_handoff_py_outputs(target):
        h_path = ROOT / h_rel
        if h_path.exists():
            aux_candidates.append((h_rel, h_path))

    for rel_aux, aux_path in aux_candidates:
        if rel_aux in aux_by_file or rel_aux in raw_tb or aux_path.name in raw_tb:
            try:
                l_loc = ast_context.localize_failure(
                    aux_path.read_text(encoding="utf-8"),
                    rel_aux,
                    traceback_text=raw_tb,
                    fault_symbols=aux_by_file.get(rel_aux) or None,
                )
                if l_loc.get("localized"):
                    aux_locs.append(l_loc)
            except Exception:
                pass

    t_loc = None
    if test_file and test_file.exists():
        try:
            t_src = test_file.read_text(encoding="utf-8")
            t_loc = ast_context.localize_failure(
                t_src,
                str(test_file.relative_to(ROOT)),
                traceback_text=raw_tb,
                fault_symbols=test_faults or None,
            )
        except Exception:
            t_loc = None

    return u_loc, aux_locs, t_loc


def run_manifest_only_anna_escalation(
    cfg: dict[str, Any],
    target: dict[str, Any],
    arch_text: str,
) -> bool:
    """Escalates repeated failures to Anna using ONLY ARCH.md + <aikiss> JSON manifests (zero raw source)."""
    uid = target["unit_id"]
    all_manifests = get_upstream_manifests_summary(exclude_uid="")
    tb_file = LOGS_DIR / f"last_failure_{uid}.log"
    err_snip = (
        tb_file.read_text(encoding="utf-8")[-2000:]
        if tb_file.exists()
        else target.get("last_error", target.get("qa_critique", "(none)"))
    )

    user_prompt = (
        f"## TASK: MANIFEST-ONLY ARCHITECTURAL ESCALATION FOR `{uid}`\n"
        f"Unit `{uid}` has failed multiple attempts. Inspect `ARCH.md`, the `<aikiss>` JSON manifests of all `lib/` modules and units below "
        "(no raw source is included), and the latest diagnostic log.\n"
        "- If the root cause is a cross-unit schema mismatch, missing upstream output, or oversized unit scope, update `ARCH.md` "
        "(setting affected unit(s) to `- status: ready_for_dev`) and emit ```file:ARCH.md```.\n"
        "- If `ARCH.md` boundaries and schemas are already sound and this is strictly an internal implementation bug in `"
        + uid
        + "`, output `STATUS: NO_OP`.\n\n"
        f"## FAILING UNIT BLOCK\n{target['raw_block']}\n\n"
        f"## ALL LIB & UNIT <aikiss> MANIFESTS\n{all_manifests or '(none)'}\n\n"
        f"## LATEST ERROR / QA DIAGNOSTIC\n```text\n{err_snip}\n```\n\n"
        f"## CURRENT ARCH.md\n{arch_text}"
    )
    resp = invoke_agent(cfg, "anna", f"anna_escalate_{uid}", user_prompt, attempt=1)
    if "STATUS: NO_OP" in resp and "```file:ARCH.md" not in resp:
        print(f"  {C.DIM}→ [ANNA-ESCALATION] Boundaries verified for {uid} (NO_OP); proceeding to escalated Coder.{C.RESET}", flush=True)
        return False
    written = extract_and_write_files(resp, allowed_prefixes=("ARCH.md",))
    if written:
        print(f"  {C.CYAN}✓ [ANNA-ESCALATION] Updated ARCH.md contracts for {uid}.{C.RESET}", flush=True)
        return True
    return False


def _get_referenced_lib_sources(unit_code: str, extra_text: str = "") -> str:
    """Returns source blocks for transitive lib/*.py modules imported by unit_code or named in extra_text."""
    if not LIB_DIR.exists():
        return ""
    lib_files = [f for f in sorted(LIB_DIR.glob("*.py")) if f.name != "__init__.py"]
    if not lib_files:
        return ""
    if len(lib_files) <= 4:
        selected = lib_files
    else:
        contents = {f: f.read_text(encoding="utf-8") for f in lib_files}
        chosen = {f for f in lib_files if f.stem in unit_code or f.stem in extra_text}
        for _ in range(2):
            combined = "\n".join(contents[f] for f in chosen)
            chosen |= {f for f in lib_files if f.stem in combined}
        selected = [f for f in lib_files if f in chosen]
    blocks = [
        f"### Library Module: lib/{f.name}\n```python\n{f.read_text(encoding='utf-8')}\n```"
        for f in selected
    ]
    return "\n\n".join(blocks)


def main() -> None:
    load_env_file()
    cfg = load_config()
    vault_dir = get_vault_dir(cfg)
    exec_cfg = cfg.get("execution", {})
    max_iterations = int(exec_cfg.get("max_iterations", 25))
    max_unit_retries = int(exec_cfg.get("max_unit_retries", 7))
    auto_esc = int(exec_cfg.get("auto_escalate_attempt", 4))
    max_file_lines = int(exec_cfg.get("max_file_lines", 300))
    max_class_lines = int(exec_cfg.get("max_class_lines", 250))
    grace_lines = _compute_file_grace_lines(exec_cfg, max_file_lines)
    surgical_enabled = bool(exec_cfg.get("surgical_patch_mode", True))

    playbook = PLAYBOOK_PATH.read_text(encoding="utf-8") if PLAYBOOK_PATH.exists() else ""
    mode = detect_execution_mode()
    unit_attempts: dict[str, int] = {}
    escalated_units: set[str] = set()
    research_iter = 0

    print(
        f"\n{C.BOLD}{C.CYAN}[alphabox loop]{C.RESET} Starting execution engine "
        f"(Mode={mode}, file_limit={max_file_lines}L (+{grace_lines}L grace), class_limit={max_class_lines}L, surgical={surgical_enabled})...\n",
        flush=True,
    )

    for step in range(1, max_iterations * 25 + 1):
        arch_text = ARCH_PATH.read_text(encoding="utf-8") if ARCH_PATH.exists() else ""
        units = parse_arch_units(arch_text)

        # 1. Initialize ARCH.md via Librarian -> Anna
        if not units:
            run_pre_anna_librarian(cfg, vault_dir)
            shortlist = SHORTLIST_PATH.read_text(encoding="utf-8") if SHORTLIST_PATH.exists() else "(no matching vault items)"
            brief_ctx = read_brief_context()
            user_prompt = (
                "## TASK: INITIALIZE PIPELINE ARCHITECTURE (ARCH.md)\n"
                "Design the end-to-end AIKISS pipeline DAG in `ARCH.md` using `### UNIT: <unit_id>` blocks with `- status: planned`.\n"
                f"Place reusable typed classes/helpers in `lib/` and keep `units/` as thin CLI entrypoints (<= {max_file_lines} lines/file, "
                f"<= {max_class_lines} lines/class). Where `VAULT_SHORTLIST.md` lists relevant verified modules/units/classes, attach "
                "`- vault_ref:`, `- reuse_mode:`, and `- adaptation_notes:`.\n"
                "Emit ```file:ARCH.md```.\n\n"
                f"## BRIEF CONTEXT\n{brief_ctx}\n\n"
                f"## PLAYBOOK.md\n{playbook}\n\n"
                f"## VAULT_SHORTLIST.md\n{shortlist}"
            )
            resp = invoke_agent(cfg, "anna", "init_arch", user_prompt)
            written = extract_and_write_files(resp, allowed_prefixes=("ARCH.md",))
            if not written:
                print(f"  {C.RED}✗ ANNA did not emit ARCH.md. Halting.{C.RESET}", flush=True)
                sys.exit(1)
            continue

        # Halt if any unit is blocked
        blocked = [u for u in units if u.get("status", "").lower() == "blocked"]
        if blocked:
            ids = ", ".join(u["unit_id"] for u in blocked)
            print(f"\n  {C.RED}✗ Execution halted: unit(s) blocked after max retries -> {ids}{C.RESET}", flush=True)
            sys.exit(1)

        # 2. PO refines `planned` units -> `ready_for_dev`
        planned = [u for u in units if u.get("status", "").lower() == "planned"]
        if planned:
            brief_ctx = read_brief_context()
            vault_specs = [
                get_vault_context_for_unit(u, vault_dir, include_code=False)
                for u in planned
                if u.get("vault_ref")
            ]
            lib_summary = get_lib_manifests_summary()
            user_prompt = (
                "## TASK: DECOMPOSE & SPECIFY PLANNED UNITS\n"
                f"Refine all `- status: planned` units in `ARCH.md` into atomic single-responsibility units (each <= {max_file_lines} lines, "
                f"no class > {max_class_lines} lines; extract shared typed classes into `lib/` or split heavy stages into sub-units upfront), "
                "verify referenced vault `SPEC.md` schemas/classes, add acceptance criteria, and transition `- status: ready_for_dev`.\n"
                "Emit ```file:ARCH.md```.\n\n"
                f"## BRIEF CONTEXT\n{brief_ctx}\n\n"
                f"## PLAYBOOK.md\n{playbook}\n\n"
                f"## EXISTING lib/ MANIFESTS\n{lib_summary or '(none)'}\n\n"
                f"## CURRENT ARCH.md\n{arch_text}\n\n"
                + ("\n\n".join(vault_specs) if vault_specs else "")
            )
            resp = invoke_agent(cfg, "po", f"po_spec_step_{step}", user_prompt)
            if "STATUS: NO_OP" not in resp:
                extract_and_write_files(resp, allowed_prefixes=("ARCH.md",))
            continue

        # 3. Deterministic Runner executes AST size gate + `ready_for_test` units
        ready_test = [u for u in units if u.get("status", "").lower() == "ready_for_test"]
        if ready_test:
            run_unit_test_and_exec(ready_test[0], cfg)
            continue

        # 4. QA audits `ready_for_qa` units -> `verified` or `qa_rejected` (with FAULT_SYMBOLS)
        ready_qa = [u for u in units if u.get("status", "").lower() == "ready_for_qa"]
        if ready_qa:
            target = ready_qa[0]
            uid = target["unit_id"]
            u_files = sorted(UNITS_DIR.glob(f"{uid}.*"))
            t_files = sorted(TESTS_DIR.glob(f"test_{uid}.*"))
            u_code = u_files[0].read_text(encoding="utf-8") if u_files else "(missing)"
            t_code = t_files[0].read_text(encoding="utf-8") if t_files else "(missing)"
            lib_sources = _get_referenced_lib_sources(u_code)
            handoff_py_blocks = [
                f"### Handoff Deliverable: {h_rel}\n```python\n{(ROOT / h_rel).read_text(encoding='utf-8')}\n```"
                for h_rel in _declared_handoff_py_outputs(target)
                if (ROOT / h_rel).exists()
            ]
            brief_ctx = read_brief_context()

            user_prompt = (
                f"## TASK: QA AUDIT FOR UNIT `{uid}`\n"
                "Audit the unit implementation, any referenced `lib/` modules, declared `handoff/*.py` deliverables, test suite, and telemetry against `PLAYBOOK.md` and `PRIMER.md`.\n"
                "Start your response with either `VERDICT: verified` or `VERDICT: qa_rejected`.\n"
                "If rejecting, include `FAULT_SYMBOLS: [\"units/" + uid + ".py::ClassName.method\"]` (or `lib/<module>.py::ClassName.method` / `handoff/<module>.py::ClassName.method`) "
                "on the next line so the runtime can send only the failing symbol(s) to Coder, followed by a concise line-specific critique.\n\n"
                f"## UNIT SPEC (ARCH.md)\n{target['raw_block']}\n\n"
                f"## PLAYBOOK.md\n{playbook}\n\n"
                f"## BRIEF CONTEXT\n{brief_ctx[:3000]}\n\n"
                f"## SOURCE CODE (units/{uid}.py)\n```python\n{u_code}\n```\n\n"
                + (f"## REFERENCED lib/ MODULES\n{lib_sources}\n\n" if lib_sources else "")
                + (f"## DECLARED handoff/*.py DELIVERABLES\n" + "\n\n".join(handoff_py_blocks) + "\n\n" if handoff_py_blocks else "")
                + f"## TEST SUITE (tests/test_{uid}.py)\n```python\n{t_code}\n```"
            )
            resp = invoke_agent(cfg, "qa", f"qa_{uid}", user_prompt)
            if re.search(r"(?im)^VERDICT:\s*verified\b", resp):
                print(f"  {C.GREEN}✓ QA verified {uid}{C.RESET}", flush=True)
                update_unit_in_arch(uid, {"status": "verified", "qa_critique": "approved", "fault_symbols": "none"})
            else:
                fault_syms = parse_qa_fault_symbols(resp)
                critique_line = " | ".join(ln.strip() for ln in resp.splitlines() if ln.strip())[:900]
                fault_str = ", ".join(fault_syms) if fault_syms else "none"
                print(f"  {C.YELLOW}⚠ QA rejected {uid} (fault_symbols: {fault_str}){C.RESET}", flush=True)
                update_unit_in_arch(
                    uid,
                    {"status": "qa_rejected", "qa_critique": critique_line, "fault_symbols": fault_str},
                )
            continue

        # 5. Coder implements/fixes `ready_for_dev`, `needs_split`, `failed_test`, or `qa_rejected` units
        dev_queue = [
            u for u in units
            if u.get("status", "").lower() in {"ready_for_dev", "needs_split", "failed_test", "qa_rejected"}
        ]
        if dev_queue:
            target = dev_queue[0]
            uid = target["unit_id"]
            status_now = target.get("status", "").lower()
            attempt = unit_attempts.get(uid, 0) + 1
            unit_attempts[uid] = attempt

            if attempt > max_unit_retries:
                print(f"  {C.RED}✗ {uid} exceeded max_unit_retries ({max_unit_retries}) -> blocked.{C.RESET}", flush=True)
                update_unit_in_arch(uid, {"status": "blocked"})
                continue

            # Manifest-only Anna architectural escalation on repeated cross-unit or contract failures
            if (
                attempt == auto_esc
                and status_now in {"failed_test", "qa_rejected"}
                and uid not in escalated_units
            ):
                escalated_units.add(uid)
                if run_manifest_only_anna_escalation(cfg, target, arch_text):
                    unit_attempts[uid] = 1
                    continue

            vault_ctx = get_vault_context_for_unit(target, vault_dir, include_code=True)
            upstream_manifests = get_upstream_manifests_summary(exclude_uid=uid)
            upstream_block = (
                f"## EXISTING LIB & UPSTREAM UNIT MANIFESTS (<aikiss> interfaces only)\n{upstream_manifests}\n\n"
                if upstream_manifests
                else ""
            )

            handoff_py_outs = _declared_handoff_py_outputs(target)
            allowed_code_prefixes = tuple([f"units/{uid}", "lib/", *handoff_py_outs])
            extra_targets_note = (
                f" or declared handoff deliverable(s) {', '.join(f'`{h}`' for h in handoff_py_outs)}"
                if handoff_py_outs
                else ""
            )

            u_files = sorted(UNITS_DIR.glob(f"{uid}.*"))
            t_files = sorted(TESTS_DIR.glob(f"test_{uid}.*"))
            u_loc, lib_locs, t_loc = _build_surgical_coder_context(
                target,
                u_files[0] if u_files else UNITS_DIR / f"{uid}.py",
                t_files[0] if t_files else None,
                surgical_enabled=surgical_enabled,
            )

            use_surgical_unit = bool((u_loc and u_loc.get("localized")) or lib_locs)
            if use_surgical_unit:
                slice_blocks: list[str] = []
                if u_loc and u_loc.get("localized"):
                    print(
                        f"  {C.CYAN}→ [AST-SLICE]{C.RESET} {uid}: {', '.join(u_loc['target_symbols'])} "
                        f"{C.DIM}(~{u_loc['token_savings_pct']}% token savings: ~{u_loc['slice_tokens_est']} vs ~{u_loc['full_file_tokens_est']} est. tokens){C.RESET}",
                        flush=True,
                    )
                    slice_blocks.append(
                        f"## SURGICAL FAILURE SLICE (units/{uid}.py)\n```text\n{u_loc['prompt_slice']}\n```"
                    )
                for l_loc in lib_locs:
                    print(
                        f"  {C.CYAN}→ [AST-SLICE]{C.RESET} {l_loc['file']}: {', '.join(l_loc['target_symbols'])} "
                        f"{C.DIM}(~{l_loc['token_savings_pct']}% token savings){C.RESET}",
                        flush=True,
                    )
                    slice_blocks.append(
                        f"## SURGICAL FAILURE SLICE ({l_loc['file']})\n```text\n{l_loc['prompt_slice']}\n```"
                    )
                for h_rel in handoff_py_outs:
                    if not (ROOT / h_rel).exists():
                        slice_blocks.append(
                            f"## MISSING DECLARED OUTPUT (`{h_rel}`)\n`{h_rel}` does not exist on disk yet. Emit ```file:{h_rel}``` if required."
                        )
                code_context_block = "\n\n".join(slice_blocks)
                emit_instruction = (
                    f"Emit minimal surgical patch block(s) using ```patch:units/{uid}.py::<symbol_name>``` or "
                    f"```patch:lib/<module>.py::<symbol_name>``` for the modified method(s)/function(s) "
                    f"(or emit complete ```file:...``` blocks ONLY for `units/{uid}.py`, `lib/<module>.py`{extra_targets_note})."
                )
            else:
                existing_parts: list[str] = []
                if u_files:
                    u_src_now = u_files[0].read_text(encoding="utf-8")
                    existing_parts.append(f"## EXISTING IMPLEMENTATION ({u_files[0].relative_to(ROOT)})\n```python\n{u_src_now}\n```")
                    lib_refs = _get_referenced_lib_sources(u_src_now, target.get("last_error", ""))
                    if lib_refs:
                        existing_parts.append(f"## REFERENCED lib/ MODULES\n{lib_refs}")
                for h_rel in handoff_py_outs:
                    h_path = ROOT / h_rel
                    if h_path.exists():
                        existing_parts.append(f"## EXISTING DECLARED DELIVERABLE ({h_rel})\n```python\n{h_path.read_text(encoding='utf-8')}\n```")
                split_note = (
                    f"\nIMPORTANT (`needs_split`): Extract reusable typed classes/functions into `lib/<module>.py` and refactor "
                    f"`units/{uid}.py` into a thin CLI runner so EVERY file is <= {max_file_lines} lines and EVERY class is <= {max_class_lines} lines.\n"
                    if status_now == "needs_split"
                    else ""
                )
                code_context_block = "\n\n".join(existing_parts)
                emit_instruction = (
                    f"{split_note}Emit ```file:units/{uid}.py``` and/or ```file:lib/<module>.py```{extra_targets_note} "
                    f"(or ```patch:lib/<module>.py::<symbol>```)."
                )

            # Pass 1: Unit implementation (and optional lib/ or declared handoff/*.py components) or surgical symbol patch
            pass1_prompt = (
                f"## TASK: {'PATCH' if use_surgical_unit else 'IMPLEMENT'} UNIT `units/{uid}.py` (PASS 1/2 — CODE)\n"
                f"Write/patch clean, single-responsibility code (<= {max_file_lines} lines/file, <= {max_class_lines} lines/class). "
                "Place reusable typed classes/algorithms in `lib/<module>.py` (with `<aikiss>` JSON header) and keep `units/<uid>.py` "
                "as a thin CLI runner matching `--input`/`--output`, `stderr` progress logs, and single-line JSON `stdout` telemetry.\n"
                f"{emit_instruction}\n\n"
                f"## UNIT BLOCK (ARCH.md)\n{target['raw_block']}\n\n"
                f"{upstream_block}"
                f"## PLAYBOOK.md\n{playbook}\n\n"
                f"{code_context_block}\n\n"
                f"{vault_ctx}"
            )
            resp1 = invoke_agent(cfg, "coder", f"code_{uid}_pass1", pass1_prompt, attempt=attempt)
            ignored_files: list[str] = []
            patched_u = apply_symbol_patches(resp1, allowed_prefixes=allowed_code_prefixes)
            written_u = extract_and_write_files(resp1, allowed_prefixes=allowed_code_prefixes, ignored_out=ignored_files)
            if not patched_u and not written_u:
                ignored_note = f" Ignored disallowed target(s): {', '.join(ignored_files)}." if ignored_files else ""
                err_msg = (
                    f"Coder emitted no valid patch/file blocks for allowed targets ({', '.join(allowed_code_prefixes)}).{ignored_note}"
                )
                print(f"  {C.YELLOW}⚠ {err_msg} Skipping test pass.{C.RESET}", flush=True)
                update_unit_in_arch(uid, {"last_error": err_msg, "attempts": str(attempt)})
                continue

            # Pass 2: Isolated pytest suite (skip on needs_split or when fault is isolated to units/ or lib/)
            impl_localized = bool((u_loc and u_loc.get("localized")) or lib_locs)
            skip_test_pass = bool(t_files) and (
                status_now == "needs_split"
                or (status_now == "qa_rejected" and not (t_loc and t_loc.get("localized")))
                or (status_now == "failed_test" and impl_localized)
            )
            if skip_test_pass:
                reason = (
                    "needs_split refactor — preserving test suite"
                    if status_now == "needs_split"
                    else "fault isolated to implementation"
                )
                print(
                    f"  {C.DIM}→ [AST-SLICE] Preserving existing tests/test_{uid}.py ({reason}).{C.RESET}",
                    flush=True,
                )
            else:
                use_surgical_test = bool(t_loc and t_loc.get("localized") and t_files)
                lib_manifests_now = get_lib_manifests_summary()
                if use_surgical_test and t_loc is not None:
                    unit_ctx_for_test = (
                        f"## UPDATED UNIT SLICE (units/{uid}.py)\n```text\n{u_loc['prompt_slice']}\n```"
                        if u_loc and u_loc.get("localized")
                        else f"## UNIT MANIFEST\n`{json.dumps(ast_context.extract_manifest(u_files[0].read_text(encoding='utf-8')), separators=(',', ':'))}`"
                    )
                    test_body_block = (
                        f"## FAILING TEST SLICE (tests/test_{uid}.py)\n"
                        f"```text\n{t_loc['prompt_slice']}\n```"
                    )
                    test_emit_instr = (
                        f"Emit minimal surgical patch block(s) ```patch:tests/test_{uid}.py::<test_fn>``` "
                        f"(or ```file:tests/test_{uid}.py``` if adding new test helpers/imports)."
                    )
                else:
                    written_u_files = sorted(UNITS_DIR.glob(f"{uid}.*"))
                    unit_code_now = written_u_files[0].read_text(encoding="utf-8") if written_u_files else "(missing)"
                    unit_ctx_for_test = (
                        f"## IMPLEMENTED UNIT (units/{uid}.py)\n```python\n{unit_code_now}\n```\n\n"
                        + (f"## SHARED lib/ MANIFESTS\n{lib_manifests_now}" if lib_manifests_now else "")
                    )
                    test_body_block = ""
                    test_emit_instr = f"Emit ONLY ```file:tests/test_{uid}.py``` (<= {max_file_lines} lines)."

                pass2_prompt = (
                    f"## TASK: {'PATCH' if use_surgical_test else 'WRITE'} UNIT TESTS `tests/test_{uid}.py` (PASS 2/2 — TESTS)\n"
                    "Ensure `pytest` coverage of schema types, `lib/` components (if used), edge cases (zeros, nulls, empty frames), "
                    "and—if `temporal_mode: causal`—the mandatory shifted-future invariance test.\n"
                    f"IMPORTANT: Load `units/{uid}.py` dynamically via `importlib.util.spec_from_file_location`.\n"
                    f"{test_emit_instr}\n\n"
                    f"## UNIT BLOCK (ARCH.md)\n{target['raw_block']}\n\n"
                    f"## PLAYBOOK.md\n{playbook}\n\n"
                    f"{unit_ctx_for_test}\n\n"
                    f"{test_body_block}\n\n"
                    f"{vault_ctx}"
                )
                resp2 = invoke_agent(cfg, "coder", f"test_{uid}_pass2", pass2_prompt, attempt=attempt)
                patched_t = apply_symbol_patches(resp2, allowed_prefixes=(f"tests/test_{uid}",)) if use_surgical_test else []
                if not patched_t:
                    extract_and_write_files(resp2, allowed_prefixes=(f"tests/test_{uid}",))

            update_unit_in_arch(uid, {"status": "ready_for_test", "attempts": str(attempt)})
            continue

        # 6. All units verified -> RESEARCH iteration or BUILD handoff + Vault archival
        all_verified = all(u.get("status", "").lower() == "verified" for u in units)
        if all_verified:
            if mode == "RESEARCH" and research_iter < max_iterations:
                research_iter += 1
                r_log = RESEARCH_LOG_PATH.read_text(encoding="utf-8") if RESEARCH_LOG_PATH.exists() else "# RESEARCH_LOG.md\n"
                metrics_snips: list[str] = []
                if DATA_DIR.exists():
                    for jf in sorted(DATA_DIR.glob("*.json")):
                        metrics_snips.append(f"### {jf.name}\n{jf.read_text(encoding='utf-8')[:3000]}")
                user_prompt = (
                    f"## TASK: RESEARCH ITERATION {research_iter}/{max_iterations}\n"
                    "Compare current metrics against `RESEARCH_LOG.md`, append a `keep` or `discard` entry, propose one falsifiable "
                    "hypothesis, update `ARCH.md` target unit(s) to `- status: ready_for_dev`, and emit `RESEARCH_LOG.md` + `ARCH.md`.\n\n"
                    f"## BRIEF CONTEXT\n{read_brief_context()}\n\n"
                    f"## CURRENT ARCH.md\n{arch_text}\n\n"
                    f"## RESEARCH_LOG.md\n{r_log}\n\n"
                    f"## DATA METRICS\n" + ("\n\n".join(metrics_snips) if metrics_snips else "(none)")
                )
                resp = invoke_agent(cfg, "researcher", f"research_iter_{research_iter}", user_prompt)
                extract_and_write_files(resp, allowed_prefixes=("RESEARCH_LOG.md", "ARCH.md"))
                continue

            # Finalize handoff via Anna
            HANDOFF_DIR.mkdir(parents=True, exist_ok=True)
            for u in units:
                out_p = u.get("output", "").strip()
                if out_p.startswith("handoff/"):
                    src_candidate = DATA_DIR / Path(out_p).name
                    dst_candidate = ROOT / out_p
                    if not dst_candidate.exists() and src_candidate.exists():
                        shutil.copy2(src_candidate, dst_candidate)

            user_prompt = (
                "## TASK: FINALIZE HANDOFF (PROJECT_COMPLETE)\n"
                "All pipeline units are `verified`. Write `handoff/HANDOFF.md` with an executive summary, verified schema contracts, "
                "shared `lib/` components, reused vault artifacts (if any), and key metrics, then output `PROJECT_COMPLETE`.\n"
                "Emit ```file:handoff/HANDOFF.md```.\n\n"
                f"## BRIEF CONTEXT\n{read_brief_context()}\n\n"
                f"## VERIFIED ARCH.md\n{arch_text}"
            )
            resp = invoke_agent(cfg, "anna", "finalize_handoff", user_prompt)
            extract_and_write_files(resp, allowed_prefixes=("handoff/",))

            # Archive verified bundle & run Librarian tree curation
            run_post_handoff_vault_curation(cfg, vault_dir)
            _mark_active_project_finished()

            print(f"\n{C.BOLD}{C.GREEN}✓ PROJECT_COMPLETE{C.RESET} — Handoff staged in ./handoff/ and indexed in ./vault/\n", flush=True)
            if HANDOFF_PATH.exists():
                print(HANDOFF_PATH.read_text(encoding="utf-8"))
            break

        time.sleep(0.2)


if __name__ == "__main__":
    main()