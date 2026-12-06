from __future__ import annotations

import argparse
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OVERLAY_DIR = ROOT / "alphabox-space"
DIST_DIR = ROOT / "dist"
STAGE_DIR = DIST_DIR / "alphabox-space"

CORE_FILES = (
    "api.py",
    "ast_context.py",
    "clean.py",
    "cli.py",
    "llm.py",
    "loop.py",
    "run.py",
    "vault_tool.py",
    "PLAYBOOK.md",
    "PRIMER.md",
)

CORE_DIRS = ("alphabox",)

OVERLAY_FILES = (
    "app.py",
    "README.md",
    "requirements.txt",
)


def build_release(version: str, include_vault: bool = False) -> Path:
    if STAGE_DIR.exists():
        shutil.rmtree(STAGE_DIR)
    STAGE_DIR.mkdir(parents=True, exist_ok=True)

    for rel in CORE_FILES:
        src = ROOT / rel
        if not src.is_file():
            raise FileNotFoundError(f"Missing core file: {src}")
        shutil.copy2(src, STAGE_DIR / rel)

    for rel_dir in CORE_DIRS:
        src_dir = ROOT / rel_dir
        if src_dir.is_dir():
            shutil.copytree(
                src_dir,
                STAGE_DIR / rel_dir,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )

    space_cfg = OVERLAY_DIR / "config.space.yaml"
    root_cfg = ROOT / "config.yaml"
    if space_cfg.is_file():
        shutil.copy2(space_cfg, STAGE_DIR / "config.yaml")
    elif root_cfg.is_file():
        shutil.copy2(root_cfg, STAGE_DIR / "config.yaml")

    for rel in OVERLAY_FILES:
        src = OVERLAY_DIR / rel
        if not src.is_file():
            raise FileNotFoundError(f"Missing Space overlay file: {src}")
        shutil.copy2(src, STAGE_DIR / rel)

    if include_vault and (ROOT / "vault").is_dir():
        shutil.copytree(
            ROOT / "vault",
            STAGE_DIR / "vault",
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )

    zip_path = DIST_DIR / f"alphabox-space-{version}.zip"
    if zip_path.exists():
        zip_path.unlink()

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for child in sorted(STAGE_DIR.rglob("*")):
            if child.is_file() and "__pycache__" not in child.parts:
                zf.write(child, arcname=str(child.relative_to(STAGE_DIR)))

    print(f"[release] Staged Space bundle at {STAGE_DIR}")
    print(f"[release] Created archive {zip_path}")
    return zip_path


def push_to_hf(repo_id: str, version: str) -> None:
    from huggingface_hub import HfApi

    api = HfApi()
    api.upload_folder(
        folder_path=str(STAGE_DIR),
        repo_id=repo_id,
        repo_type="space",
        commit_message=f"Release {version}",
    )
    print(f"[release] Published {version} to https://huggingface.co/spaces/{repo_id}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Package and publish Alphabox Hugging Face Space.")
    parser.add_argument("--version", default="v0.1.4", help="Release version tag (e.g. v0.1.4)")
    parser.add_argument("--include-vault", action="store_true", help="Bundle local vault/ directory")
    parser.add_argument("--push", metavar="REPO_ID", help="Push staged folder to HF Space (e.g. milankazarka/alphabox)")
    args = parser.parse_args()

    build_release(version=args.version, include_vault=args.include_vault)
    if args.push:
        push_to_hf(repo_id=args.push, version=args.version)
    return 0


if __name__ == "__main__":
    sys.exit(main())