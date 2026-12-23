#!/usr/bin/env bash
# AIKISS: WORKSPACE by Milan Kazarka
# Author: Milan Kazarka (https://www.linkedin.com/in/milankazarka/ | milan.kazarka.office@gmail.com)
# Architecture: AIKISS (https://aikiss.dev)

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSION="$(date +"%Y%m%d-%H%M%S")"
RELEASE_NAME="aikiss-workspace-${VERSION}"
RELEASES_ROOT="${ROOT_DIR}/releases"
RELEASE_DIR="${RELEASES_ROOT}/${RELEASE_NAME}"

echo "▶ Creating clean release snapshot: ${RELEASE_NAME}"
mkdir -p "${RELEASE_DIR}"

rsync -av \
  --exclude=".git" \
  --exclude=".gitignore" \
  --exclude=".venv" \
  --exclude=".env" \
  --exclude=".env.*" \
  --exclude="__pycache__" \
  --exclude="*.pyc" \
  --exclude=".pytest_cache" \
  --exclude="releases" \
  --exclude="aw" \
  --exclude="data/*" \
  --exclude="handoff/*" \
  --exclude="logs/*" \
  --exclude="units/*" \
  --exclude="tests/*" \
  --exclude="brief/*" \
  --exclude="vault/*" \
  --exclude="ARCH.md" \
  --exclude="RESEARCH_LOG.md" \
  --exclude="VAULT_SHORTLIST.md" \
  "${ROOT_DIR}/" "${RELEASE_DIR}/"

for dir in brief data handoff logs units tests vault; do
  mkdir -p "${RELEASE_DIR}/${dir}"
  touch "${RELEASE_DIR}/${dir}/.gitkeep"
done

chmod +x "${RELEASE_DIR}/install.sh" "${RELEASE_DIR}/create_release.sh" "${RELEASE_DIR}/vault_tool.py"

echo ""
echo "✓ Release packaged at: ${RELEASE_DIR}"
echo "  Contents:"
ls -la "${RELEASE_DIR}"