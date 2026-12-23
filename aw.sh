#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_PY="$ROOT_DIR/.venv/bin/python3"

if [ -x "$VENV_PY" ]; then
  PY="$VENV_PY"
else
  PY="$(command -v python3)"
fi

ensure_mcp_deps() {
  if [ ! -x "$VENV_PY" ] && ! "$PY" -c "import yaml, pytest, polars, numpy" 2>/dev/null; then
    "$PY" "$ROOT_DIR/cli.py" help >&2
    [ -x "$VENV_PY" ] && PY="$VENV_PY"
  fi
}

if [ "${1:-}" = "mcp" ]; then
  shift
  ensure_mcp_deps
  exec "$PY" "$ROOT_DIR/mcp_server.py" "$@"
fi
if [ "${1:-}" = "mcp-http" ]; then
  shift
  ensure_mcp_deps
  exec "$PY" "$ROOT_DIR/mcp_http.py" "$@"
fi
exec "$PY" "$ROOT_DIR/cli.py" "$@"