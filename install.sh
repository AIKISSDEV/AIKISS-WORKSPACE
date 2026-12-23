#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

export PIP_DISABLE_PIP_VERSION_CHECK=1
export PIP_KEYRING_PROVIDER=disabled

echo "→ Finding Python 3.11+..."
PY_BIN=""
for candidate in python3.13 python3.12 python3.11 /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    VER=$("$candidate" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
    MAJOR=$(echo "$VER" | cut -d. -f1)
    MINOR=$(echo "$VER" | cut -d. -f2)
    if [ "$MAJOR" -ge 3 ] && [ "$MINOR" -ge 11 ]; then
      PY_BIN="$(command -v "$candidate")"
      echo "  ✓ Using $PY_BIN (Python $VER)"
      break
    fi
  fi
done

if [ -z "$PY_BIN" ]; then
  echo "✗ Python 3.11+ is required (Apple system Python 3.9 lacks prebuilt wheels for modern polars/numpy)." >&2
  echo "  Install via Homebrew: brew install python@3.13" >&2
  exit 1
fi

# Recreate .venv if it was previously created with Python < 3.11
if [ -d ".venv" ]; then
  VENV_VER=$(.venv/bin/python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || echo "0.0")
  VENV_MINOR=$(echo "$VENV_VER" | cut -d. -f2)
  if [ "$VENV_MINOR" -lt 11 ]; then
    echo "→ Removing old Python $VENV_VER .venv..."
    rm -rf .venv
  fi
fi

if [ ! -d ".venv" ]; then
  echo "→ Creating .venv with $PY_BIN..."
  "$PY_BIN" -m venv .venv
fi

echo "→ Installing dependencies (prebuilt binary wheels only)..."
if [ -f "requirements.txt" ]; then
  .venv/bin/python3 -m pip install --only-binary=:all: -r requirements.txt
else
  .venv/bin/python3 -m pip install --only-binary=:all: pyyaml pytest polars numpy
fi

if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
  echo "→ Created .env from .env.example"
fi

cat <<'EOF' > "$ROOT_DIR/aw"
#!/usr/bin/env bash
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "${1:-}" = "mcp" ]; then
  shift
  exec "$ROOT_DIR/.venv/bin/python3" "$ROOT_DIR/mcp_server.py" "$@"
fi
if [ "${1:-}" = "mcp-http" ]; then
  shift
  exec "$ROOT_DIR/.venv/bin/python3" "$ROOT_DIR/mcp_http.py" "$@"
fi
exec "$ROOT_DIR/.venv/bin/python3" "$ROOT_DIR/cli.py" "$@"
EOF
chmod +x "$ROOT_DIR/aw"

echo "✓ Done. Launch anytime with: ./aw"