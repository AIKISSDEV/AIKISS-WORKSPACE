#!/usr/bin/env python3
"""
AIKISS: WORKSPACE by Milan Kazarka
Author: Milan Kazarka (https://www.linkedin.com/in/milankazarka/ | milan.kazarka.office@gmail.com)
Architecture: AIKISS (https://aikiss.dev)

unit_id: clean
purpose: Workspace reset utility (soft reset preserves ARCH.md & units; --hard wipes generated units/ARCH.md; never touches brief/ or vault/).
temporal_mode: full_sample
input_schema:
  - CLI flag: [--hard]
output_schema:
  - cleaned workspace directories and reset ARCH.md unit statuses
"""
from __future__ import annotations

import argparse
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
HANDOFF_DIR = ROOT / "handoff"
LOGS_DIR = ROOT / "logs"
UNITS_DIR = ROOT / "units"
TESTS_DIR = ROOT / "tests"
ARCH_PATH = ROOT / "ARCH.md"
RESEARCH_LOG_PATH = ROOT / "RESEARCH_LOG.md"
SHORTLIST_PATH = ROOT / "VAULT_SHORTLIST.md"

TRANSIENT_ARCH_FIELDS = {"telemetry", "last_error", "qa_critique", "attempts"}


def clear_directory_contents(directory: Path) -> int:
    if not directory.exists():
        return 0
    removed = 0
    for item in directory.iterdir():
        if item.name == ".gitkeep" or (directory.name == "logs" and item.name == "mcp_jobs"):
            continue
        if item.is_dir():
            shutil.rmtree(item)
            removed += 1
        else:
            item.unlink()
            removed += 1
    return removed


def reset_arch_statuses(arch_path: Path) -> None:
    if not arch_path.exists():
        return
    text = arch_path.read_text(encoding="utf-8")
    out_lines: list[str] = []
    for line in text.splitlines():
        m = re.match(r"^(\s*-\s*)([a-zA-Z0-9_]+)(\s*:\s*)(.+)$", line)
        if m:
            key = m.group(2).lower()
            val = m.group(4).strip().lower()
            if key in TRANSIENT_ARCH_FIELDS:
                continue
            if key == "status" and val != "planned":
                out_lines.append(f"{m.group(1)}status{m.group(3)}ready_for_dev")
                continue
        out_lines.append(line)
    arch_path.write_text("\n".join(out_lines).rstrip() + "\n", encoding="utf-8")


def clean_workspace(hard: bool = False) -> None:
    for d in (DATA_DIR, HANDOFF_DIR, LOGS_DIR):
        count = clear_directory_contents(d)
        print(f"  ✓ Cleared {d.name}/ ({count} item(s))")

    if SHORTLIST_PATH.exists():
        SHORTLIST_PATH.unlink()
        print("  ✓ Removed transient VAULT_SHORTLIST.md")

    if hard:
        for d in (UNITS_DIR, TESTS_DIR):
            count = clear_directory_contents(d)
            print(f"  ✓ Cleared {d.name}/ ({count} item(s))")
        for f in (ARCH_PATH, RESEARCH_LOG_PATH):
            if f.exists():
                f.unlink()
                print(f"  ✓ Removed {f.name}")
        print("  ✓ Hard clean complete (brief/ and vault/ preserved).")
    else:
        reset_arch_statuses(ARCH_PATH)
        print("  ✓ Soft clean complete (ARCH.md statuses reset; brief/ and vault/ preserved).")


def main() -> None:
    parser = argparse.ArgumentParser(description="AIKISS: WORKSPACE cleaner")
    parser.add_argument("--hard", action="store_true", help="Also wipe units/, tests/, ARCH.md, and RESEARCH_LOG.md")
    args = parser.parse_args()
    clean_workspace(hard=args.hard)


if __name__ == "__main__":
    main()