#!/usr/bin/env python3
"""
<aikiss>
{
  "unit_id": "mcp_ops",
  "purpose": "Security-bounded workspace status, artifact, AST, vault, config, and unit-runner operations for mcp_server.py.",
  "temporal_mode": "stateful_session",
  "inputs": {
    "workspace_root": "AIKISS: WORKSPACE root directory"
  },
  "outputs": {
    "results": "JSON-serializable dicts for MCP tools and resources"
  }
}
</aikiss>
"""
# AIKISS: WORKSPACE by Milan Kazarka
from __future__ import annotations

import contextlib
import io
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import ast_context
import config_loader
import loop
import mcp_jobs
import vault_tool

ROOT = Path(__file__).resolve().parent
ARCH_PATH = ROOT / "ARCH.md"
GOAL_PATH = ROOT / "brief" / "goal.md"
HANDOFF_PATH = ROOT / "handoff" / "HANDOFF.md"
PROJECTS_DIR = ROOT / "projects"
PROJECT_STATE_PATH = ROOT / ".aikiss_projects.json"

READ_ALLOW_FILES = frozenset({"ARCH.md", "PRIMER.md", "PLAYBOOK.md", "RESEARCH_LOG.md", "VAULT_SHORTLIST.md", "README.md", "TODO.md"})
READ_ALLOW_DIRS = ("brief", "lib", "units", "tests", "handoff", "logs", "vault")
WRITE_PY_DIRS = ("lib", "units", "tests")
BLOCKED_SUFFIXES = frozenset({".db", ".db-shm", ".db-wal", ".parquet", ".zip", ".pyc", ".png", ".jpg", ".jpeg", ".pdf"})

op_start_run = mcp_jobs.op_start_run
op_job_status = mcp_jobs.op_job_status
op_job_cancel = mcp_jobs.op_job_cancel


def _safe_resolve(rel_path: str, allowed_dirs: tuple[str, ...], allowed_files: frozenset[str] = frozenset()) -> Path:
    raw = str(rel_path or "").strip()
    if not raw or raw.startswith(("/", "\\")):
        raise ValueError(f"Path must be relative to workspace root: '{raw}'")
    target = (ROOT / raw).resolve()
    root_res = ROOT.resolve()
    if not target.is_relative_to(root_res):
        raise ValueError(f"Path escapes workspace root: '{raw}'")
    low = target.name.lower()
    if low == ".env" or low.startswith(".env.") or low.endswith((".pem", ".key")):
        raise ValueError(f"Access to secret file is blocked: '{raw}'")
    if target.relative_to(root_res).as_posix() in allowed_files:
        return target
    if any(target.is_relative_to((ROOT / d).resolve()) for d in allowed_dirs):
        return target
    raise ValueError(f"Path outside allowed locations ({', '.join(allowed_dirs)}): '{raw}'")


def _load_project_state() -> dict[str, Any]:
    if PROJECT_STATE_PATH.exists():
        try:
            data = json.loads(PROJECT_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {"active_id": None, "projects": {}}


def _ensure_vault() -> Path:
    cfg = config_loader.load_config(ROOT / "config.yaml")
    v_dir = loop.get_vault_dir(cfg)
    vault_tool.ensure_vault(v_dir)
    return v_dir


def op_status() -> dict[str, Any]:
    cfg = config_loader.load_config(ROOT / "config.yaml")
    exec_cfg = cfg.get("execution", {})
    roles = {
        r: dict(zip(("provider", "model", "thinking", "escalated"), config_loader.resolve_role_config(cfg, r)))
        for r in ("anna", "po", "coder", "qa", "librarian", "researcher")
        if r in (cfg.get("roles") or {})
    }
    v_dir = loop.get_vault_dir(cfg)
    bundles = [d.name for d in (v_dir / "bundles").iterdir() if d.is_dir()] if (v_dir / "bundles").exists() else []
    idx_file = v_dir / "INDEX.jsonl"
    sym_cnt = sum(1 for ln in idx_file.read_text(encoding="utf-8").splitlines() if ln.strip()) if idx_file.exists() else 0
    counts = {
        d: sum(1 for f in (ROOT / d).iterdir() if f.is_file() and not f.name.startswith(".") and f.name != "__init__.py")
        if (ROOT / d).exists() else 0
        for d in ("lib", "units", "tests", "data", "handoff", "logs")
    }
    return {
        "active_project": _load_project_state().get("active_id"),
        "running_lock": mcp_jobs.read_lock(),
        "roles": roles,
        "limits": {
            "max_file_lines": int(exec_cfg.get("max_file_lines", 300)),
            "max_class_lines": int(exec_cfg.get("max_class_lines", 250)),
            "surgical_patch_mode": bool(exec_cfg.get("surgical_patch_mode", True)),
        },
        "arch_units": mcp_jobs.arch_summary(ARCH_PATH),
        "vault": {"bundles": len(bundles), "symbols": sym_cnt},
        "file_counts": counts,
    }


def op_list_projects() -> dict[str, Any]:
    state = _load_project_state()
    active_id = state.get("active_id")
    disk_ids = sorted(d.name for d in PROJECTS_DIR.iterdir() if d.is_dir()) if PROJECTS_DIR.exists() else []
    items = [
        {
            "id": pid,
            "active": pid == active_id,
            "status": (state.get("projects") or {}).get(pid, {}).get("status", "finished" if (PROJECTS_DIR / pid / "handoff" / "HANDOFF.md").exists() else "in_progress"),
            "goal": (state.get("projects") or {}).get(pid, {}).get("goal", ""),
        }
        for pid in disk_ids
    ]
    return {"active_id": active_id, "projects": items}


def op_read_artifact(path: str, start_line: int = 1, end_line: int = 300) -> dict[str, Any]:
    target = _safe_resolve(path, READ_ALLOW_DIRS, READ_ALLOW_FILES)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"File not found: '{path}'")
    if target.suffix.lower() in BLOCKED_SUFFIXES:
        raise ValueError(f"Binary artifact cannot be read as text: '{path}'")
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    s, e = max(1, int(start_line)), min(len(lines), max(max(1, int(start_line)), int(end_line)))
    return {"path": target.relative_to(ROOT.resolve()).as_posix(), "total_lines": len(lines), "start_line": s, "end_line": e, "content": "\n".join(lines[s - 1 : e])}


def op_ast_lint() -> dict[str, Any]:
    cfg = config_loader.load_config(ROOT / "config.yaml")
    max_f = int(cfg.get("execution", {}).get("max_file_lines", 300))
    max_c = int(cfg.get("execution", {}).get("max_class_lines", 250))
    results: list[dict[str, Any]] = []
    for folder in WRITE_PY_DIRS:
        for py in sorted(p for p in (ROOT / folder).glob("*.py") if p.name != "__init__.py") if (ROOT / folder).exists() else []:
            rel, src = py.relative_to(ROOT).as_posix(), py.read_text(encoding="utf-8")
            try:
                res = ast_context.check_size_limits(src, rel, max_file_lines=max_f, max_class_lines=max_c)
                res["manifest_present"] = "<aikiss>" in src
                results.append(res)
            except SyntaxError as exc:
                results.append({"passed": False, "file": rel, "status": "syntax_error", "error": f"line {exc.lineno}: {exc.msg}"})
    return {"max_file_lines": max_f, "max_class_lines": max_c, "total": len(results), "failed_count": sum(1 for r in results if not r.get("passed")), "files": results}


def op_ast_manifest(path: str) -> dict[str, Any]:
    target = _safe_resolve(path, WRITE_PY_DIRS)
    if not target.exists():
        raise FileNotFoundError(f"File not found: '{path}'")
    return ast_context.extract_manifest(target.read_text(encoding="utf-8"))


def op_ast_localize(path: str, traceback_text: str = "", fault_symbols: list[str] | None = None) -> dict[str, Any]:
    target = _safe_resolve(path, WRITE_PY_DIRS)
    if not target.exists():
        raise FileNotFoundError(f"File not found: '{path}'")
    return ast_context.localize_failure(target.read_text(encoding="utf-8"), target.relative_to(ROOT).as_posix(), traceback_text, fault_symbols)


def op_ast_patch_symbol(path: str, symbol: str, code: str) -> dict[str, Any]:
    if mcp_jobs.read_lock():
        raise RuntimeError("Workspace run lock is active; wait for or cancel the running job first.")
    target = _safe_resolve(path, WRITE_PY_DIRS)
    if not target.exists():
        raise FileNotFoundError(f"File not found: '{path}'")
    target.write_text(ast_context.patch_symbol(target.read_text(encoding="utf-8"), symbol, code), encoding="utf-8")
    return {"status": "patched", "path": target.relative_to(ROOT).as_posix(), "symbol": symbol}


def op_vault_tree() -> dict[str, Any]:
    return {"content": (_ensure_vault() / "TREE.md").read_text(encoding="utf-8")}


def op_vault_search(query: str = "", kind: str = "", limit: int = 10) -> dict[str, Any]:
    hits = vault_tool.search_vault(_ensure_vault(), query=query, kind=kind, limit=max(1, min(int(limit), 30)))
    return {"count": len(hits), "hits": hits}


def op_vault_inspect(target: str, include_code: bool = False) -> dict[str, Any]:
    return {"target": target, "content": vault_tool.inspect_target(_ensure_vault(), target, include_code=include_code)}


def op_vault_archive(slug: str = "") -> dict[str, Any]:
    with contextlib.redirect_stdout(io.StringIO()):
        return vault_tool.archive_handoff(ROOT, _ensure_vault(), explicit_slug=slug)


def op_write_goal(content: str) -> dict[str, Any]:
    if mcp_jobs.read_lock():
        raise RuntimeError("Workspace run lock is active.")
    GOAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    GOAL_PATH.write_text(str(content).rstrip() + "\n", encoding="utf-8")
    return {"status": "written", "path": "brief/goal.md", "bytes": GOAL_PATH.stat().st_size}


def op_set_model(role: str, provider: str, model: str, thinking: str | None = None) -> dict[str, Any]:
    cfg_path = ROOT / "config.yaml"
    cfg = config_loader.load_config(cfg_path)
    roles = cfg.setdefault("roles", {})
    if role not in roles:
        raise ValueError(f"Unknown role '{role}'. Available: {', '.join(roles.keys())}")
    entry = {**roles[role], "provider": provider.strip().lower(), "model": model.strip()}
    if thinking:
        entry["thinking"] = thinking.strip().lower()
    roles[role] = entry
    config_loader.save_config(cfg, cfg_path)
    return {"status": "updated", "role": role, "config": entry}


def op_clean(hard: bool = False, confirm: bool = False) -> dict[str, Any]:
    if mcp_jobs.read_lock():
        raise RuntimeError("Workspace run lock is active.")
    if hard and not confirm:
        raise ValueError("Hard clean deletes units/, tests/, ARCH.md, and RESEARCH_LOG.md; pass confirm=true.")
    proc = subprocess.run([sys.executable, str(ROOT / "clean.py")] + (["--hard"] if hard else []), cwd=str(ROOT), capture_output=True, text=True, check=False)
    return {"exit_code": proc.returncode, "hard": hard, "output": (proc.stdout + proc.stderr).strip()}


def op_run_unit_tests(unit_id: str) -> dict[str, Any]:
    if mcp_jobs.read_lock():
        raise RuntimeError("Workspace run lock is active.")
    uid = unit_id.strip()
    if not re.fullmatch(r"[A-Za-z0-9_]+", uid):
        raise ValueError(f"Invalid unit_id: '{uid}'")
    arch_text = ARCH_PATH.read_text(encoding="utf-8") if ARCH_PATH.exists() else ""
    matches = [u for u in loop.parse_arch_units(arch_text) if u["unit_id"] == uid]
    if not matches:
        raise ValueError(f"Unit '{uid}' not found in ARCH.md")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        loop.run_unit_test_and_exec(matches[0], config_loader.load_config(ROOT / "config.yaml"))
    after = [u for u in loop.parse_arch_units(ARCH_PATH.read_text(encoding="utf-8")) if u["unit_id"] == uid]
    u_after = after[0] if after else {}
    return {"unit_id": uid, "status": u_after.get("status", "unknown"), "last_error": u_after.get("last_error", ""), "telemetry": u_after.get("telemetry", ""), "log_tail": buf.getvalue()[-2500:]}


RESOURCES = (
    ("aikiss://status", "Workspace Status", "application/json"),
    ("aikiss://arch", "ARCH.md Blackboard", "text/markdown"),
    ("aikiss://goal", "brief/goal.md", "text/markdown"),
    ("aikiss://handoff", "handoff/HANDOFF.md", "text/markdown"),
    ("aikiss://vault/tree", "vault/TREE.md", "text/markdown"),
)


def list_resources() -> list[dict[str, str]]:
    return [{"uri": u, "name": n, "mimeType": m} for u, n, m in RESOURCES]


def read_resource(uri: str) -> dict[str, Any]:
    if uri == "aikiss://status":
        return {"uri": uri, "mimeType": "application/json", "text": json.dumps(op_status(), indent=2)}
    if uri == "aikiss://vault/tree":
        return {"uri": uri, "mimeType": "text/markdown", "text": op_vault_tree()["content"]}
    path = {"aikiss://arch": ARCH_PATH, "aikiss://goal": GOAL_PATH, "aikiss://handoff": HANDOFF_PATH}.get(uri)
    if path is None:
        raise ValueError(f"Unknown resource URI: '{uri}'")
    return {"uri": uri, "mimeType": "text/markdown", "text": path.read_text(encoding="utf-8") if path.exists() else ""}
