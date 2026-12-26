#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"
view="${1:-factors}"

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required. Install it from https://docs.astral.sh/uv/getting-started/installation/" >&2
  exit 1
fi

echo "==> Syncing Python dependencies..."
uv sync --frozen --all-extras

if [[ ! -f web/dist/index.html ]]; then
  if ! command -v npm >/dev/null 2>&1; then
    echo "web/dist is missing and npm is unavailable. Install Node.js 20+ and retry." >&2
    exit 1
  fi
  echo "==> Building the web workbench..."
  npm --prefix web ci
  npm --prefix web run build
fi

exec .venv/bin/python tools/open_workbench.py --view "$view" --port "${PORT:-8765}"
