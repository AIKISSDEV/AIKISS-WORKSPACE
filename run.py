#!/usr/bin/env python3
"""
unit_id: run
purpose: Safe entrypoint that activates .venv, verifies LLM connectivity, cleans artifacts, and starts loop.py.
temporal_mode: full_sample
input_schema:
  - flags: [--no-clean, --hard, --unit <id>, --dry-run, --local-fallback]
output_schema:
  - launches loop.py inside .venv
"""
from __future__ import annotations

import argparse
import inspect
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_PYTHON = ROOT / ".venv" / "bin" / "python3"


def ensure_venv() -> None:
    if VENV_PYTHON.exists() and Path(sys.executable).resolve() != VENV_PYTHON.resolve():
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), *sys.argv])


def _run_preflight(cfg: dict, cfg_path: Path, allow_local_fallback: bool) -> bool:
    import config_loader
    from llm import AgentRouter

    router = AgentRouter(cfg=cfg, config_path=cfg_path)
    params = inspect.signature(router.preflight_check).parameters

    for kw in ("allow_local_fallback", "use_local_fallback", "local_fallback"):
        if kw in params:
            return bool(router.preflight_check(**{kw: allow_local_fallback}))

    preflight_res = router.preflight_check()
    if isinstance(preflight_res, tuple):
        ok, details = bool(preflight_res[0]), preflight_res[1]
        if not ok:
            for r_name, (r_ok, r_note) in (details or {}).items():
                if not r_ok:
                    print(f"Preflight failed [{r_name}]: {r_note}", file=sys.stderr)
    else:
        ok = bool(preflight_res)
    if ok:
        return True

    if not allow_local_fallback:
        return False

    fb = config_loader.get_local_fallback(cfg)
    if not fb:
        print("Preflight failed and no 'local_fallback' is configured in config.yaml.", file=sys.stderr)
        return False

    print(f"Primary provider check failed; switching roles to local_fallback ({fb['provider']}:{fb['model']})...")
    for role_name in list((cfg.get("roles") or {}).keys()):
        cfg["roles"][role_name] = {
            "provider": fb["provider"],
            "model": fb["model"],
            "thinking": fb["thinking"],
        }
    cfg["escalation_target"] = {
        "provider": fb["provider"],
        "model": fb["model"],
        "thinking": fb["thinking"],
    }
    config_loader.save_config(cfg, cfg_path)
    fallback_router = AgentRouter(cfg=cfg, config_path=cfg_path)
    return bool(fallback_router.preflight_check())


def main() -> None:
    ensure_venv()

    parser = argparse.ArgumentParser(description="Verify LLM connection, clean workspace, and run AIKISS: WORKSPACE loop.")
    parser.add_argument("--no-clean", action="store_true", help="Skip cleanup and resume existing ARCH.md state.")
    parser.add_argument("--hard", action="store_true", help="Delete ARCH.md as well so ANNA rebuilds from scratch.")
    parser.add_argument("--unit", type=str, default=None, help="Clean/reset only a single unit_id before running.")
    parser.add_argument("--dry-run", action="store_true", help="Run preflight + cleanup only; do not start loop.py.")
    parser.add_argument(
        "--local-fallback",
        action="store_true",
        help="Fall back to configured local_fallback in config.yaml if primary provider check fails.",
    )
    args = parser.parse_args()

    import config_loader

    cfg_path = ROOT / "config.yaml"
    cfg = config_loader.load_config(cfg_path)
    if not _run_preflight(cfg, cfg_path, allow_local_fallback=args.local_fallback):
        sys.exit(1)

    if not args.no_clean:
        clean_cmd = [sys.executable, str(ROOT / "clean.py")]
        if args.hard:
            clean_cmd.append("--hard")
        if args.unit:
            clean_cmd += ["--unit", args.unit]
        subprocess.run(clean_cmd, check=True)

    if args.dry_run:
        print("Dry run complete (--dry-run specified; skipping loop.py).")
        return

    try:
        subprocess.run([sys.executable, str(ROOT / "loop.py")], check=True)
    except KeyboardInterrupt:
        print("\nInterrupted by user.")
    except subprocess.CalledProcessError as exc:
        print(f"\nExecution stopped (exit code {exc.returncode}). Check logs/ for details.")
        sys.exit(exc.returncode)


if __name__ == "__main__":
    main()