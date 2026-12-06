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
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_PYTHON = ROOT / ".venv" / "bin" / "python3"


def ensure_venv() -> None:
    if VENV_PYTHON.exists() and Path(sys.executable).resolve() != VENV_PYTHON.resolve():
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), *sys.argv])


def main() -> None:
    ensure_venv()

    parser = argparse.ArgumentParser(description="Verify LLM connection, clean workspace, and run alphabox.ai loop.")
    parser.add_argument("--no-clean", action="store_true", help="Skip cleanup and resume existing ARCH.md state.")
    parser.add_argument("--hard", action="store_true", help="Delete ARCH.md as well so ANNA rebuilds from scratch.")
    parser.add_argument("--unit", type=str, default=None, help="Clean/reset only a single unit_id before running.")
    parser.add_argument("--dry-run", action="store_true", help="Run preflight + cleanup only; do not start loop.py.")
    parser.add_argument("--local-fallback", action="store_true", help="Fall back to local Ollama if Gemini API check fails.")
    args = parser.parse_args()

    from llm import AgentRouter
    router = AgentRouter(str(ROOT / "config.yaml"))
    if not router.preflight_check(fallback_to_ollama=args.local_fallback):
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