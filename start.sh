#!/usr/bin/env bash
# SCHOOL CLERK PRO - one-click start (Linux / macOS).
# Run: ./start.sh   (first run installs everything; data is kept in ./data)
set -euo pipefail
cd "$(dirname "$0")"
VENV_PY="backend/.venv/bin/python"
if [ ! -x "$VENV_PY" ]; then
  PY=""
  for c in python3.13 python3.12 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)'; then PY="$c"; break; fi
  done
  if [ -z "$PY" ]; then
    echo "  Python 3.12 or newer is needed: https://www.python.org/downloads/"
    exit 1
  fi
  echo "  Creating the application's Python environment (first run)..."
  "$PY" -m venv backend/.venv
fi
if [ ! -f frontend/out/index.html ] && ! command -v npm >/dev/null 2>&1; then
  echo "  Node.js is needed once to build the web app: https://nodejs.org"
  exit 1
fi
exec "$VENV_PY" tools/launcher.py "$@"
