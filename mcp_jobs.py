#!/usr/bin/env python3
"""
<aikiss>
{
  "unit_id": "mcp_jobs",
  "purpose": "Single-writer lock (.aikiss_run.lock) and detached async job manager (start/status/cancel) for mcp_server.py.",
  "temporal_mode": "stateful_session",
  "inputs": {
    "mode": "run | resume | request | continue"
  },
  "outputs": {
    "job_meta": "JSON job metadata, live state, ARCH.md unit statuses, and log tail"
  }
}
</aikiss>
"""
# AIKISS: WORKSPACE by Milan Kazarka
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import loop

ROOT = Path(__file__).resolve().parent
ARCH_PATH = ROOT / "ARCH.md"
LOCK_PATH = ROOT / ".aikiss_run.lock"
JOBS_DIR = ROOT / "logs" / "mcp_jobs"
_ACTIVE_PROCS: dict[str, subprocess.Popen[bytes]] = {}


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_lock() -> dict[str, Any] | None:
    if not LOCK_PATH.exists():
        return None
    try:
        data = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
        if pid_alive(int(data.get("pid", 0))):
            return data
        LOCK_PATH.unlink(missing_ok=True)
    except Exception:
        LOCK_PATH.unlink(missing_ok=True)
    return None


def arch_summary(arch_path: Path | None = None) -> list[dict[str, str]]:
    p = arch_path if arch_path is not None else ARCH_PATH
    if not p.exists():
        return []
    units = loop.parse_arch_units(p.read_text(encoding="utf-8"))
    return [
        {"unit_id": u["unit_id"], "status": u.get("status", "unknown"), "attempts": u.get("attempts", "0")}
        for u in units
    ]


def op_start_run(mode: str = "run", prompt: str = "", hard: bool = False, local_fallback: bool = False) -> dict[str, Any]:
    lock = read_lock()
    if lock:
        raise RuntimeError(f"Another job is already running: {lock.get('job_id')} (pid={lock.get('pid')})")
    mode_norm = mode.strip().lower()
    if mode_norm == "run":
        cmd = [sys.executable, "-u", str(ROOT / "run.py")] + (["--hard"] if hard else []) + (["--local-fallback"] if local_fallback else [])
    elif mode_norm == "resume":
        cmd = [sys.executable, "-u", str(ROOT / "loop.py")]
    elif mode_norm in {"request", "continue"}:
        if not prompt.strip():
            raise ValueError(f"mode='{mode_norm}' requires a non-empty prompt")
        cmd = [sys.executable, "-u", str(ROOT / "cli.py"), mode_norm, prompt.strip()]
    else:
        raise ValueError("mode must be one of: run, resume, request, continue")

    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    job_id = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}_{uuid.uuid4().hex[:6]}"
    log_path = JOBS_DIR / f"{job_id}.log"
    meta_path = JOBS_DIR / f"{job_id}.json"
    env = dict(os.environ)
    env["AIKISS_HEADLESS"] = "1"
    env["PYTHONUNBUFFERED"] = "1"

    with open(log_path, "wb") as log_fp:
        proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL, stdout=log_fp, stderr=subprocess.STDOUT, start_new_session=True)
    _ACTIVE_PROCS[job_id] = proc
    meta = {
        "job_id": job_id,
        "mode": mode_norm,
        "pid": proc.pid,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "log_file": log_path.relative_to(ROOT).as_posix(),
        "state": "running",
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    LOCK_PATH.write_text(json.dumps(meta) + "\n", encoding="utf-8")
    return meta


def op_job_status(job_id: str, tail_lines: int = 50) -> dict[str, Any]:
    jid = job_id.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", jid):
        raise ValueError(f"Invalid job_id: '{jid}'")
    meta_path = JOBS_DIR / f"{jid}.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"Job not found: '{jid}'")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    proc = _ACTIVE_PROCS.get(jid)
    exit_code: int | None = meta.get("exit_code")
    if proc is not None:
        rc = proc.poll()
        if rc is None:
            meta["state"] = "running"
        else:
            exit_code = rc
            meta["state"] = "completed" if rc == 0 else "failed"
            meta["exit_code"] = rc
            _ACTIVE_PROCS.pop(jid, None)
    elif meta.get("state") == "running" and not pid_alive(int(meta.get("pid", 0))):
        meta["state"] = "stopped"
    if meta.get("state") != "running":
        lock = read_lock()
        if lock and lock.get("job_id") == jid:
            LOCK_PATH.unlink(missing_ok=True)
        meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    log_path = ROOT / meta["log_file"]
    tail = "\n".join(log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-max(1, int(tail_lines)):]) if log_path.exists() else ""
    return {**meta, "exit_code": exit_code, "arch_units": arch_summary(), "log_tail": tail}


def op_job_cancel(job_id: str) -> dict[str, Any]:
    jid = job_id.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", jid):
        raise ValueError(f"Invalid job_id: '{jid}'")
    meta_path = JOBS_DIR / f"{jid}.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"Job not found: '{jid}'")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    pid = int(meta.get("pid", 0))
    if pid_alive(pid):
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except Exception:
            os.kill(pid, signal.SIGTERM)
    meta["state"] = "cancelled"
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    lock = read_lock()
    if lock and lock.get("job_id") == jid:
        LOCK_PATH.unlink(missing_ok=True)
    _ACTIVE_PROCS.pop(jid, None)
    return meta
