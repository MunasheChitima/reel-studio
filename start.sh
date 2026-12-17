#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "ERROR: ffmpeg is required. On macOS run: brew install ffmpeg"
  exit 1
fi

PY="${PYTHON:-python3}"
if [ ! -d ".venv" ]; then
  echo "Creating Python virtual environment (.venv)..."
  "$PY" -m venv .venv
  .venv/bin/pip install --upgrade pip >/dev/null
  .venv/bin/pip install -r requirements.txt
fi

PORT="${STUDIO_PORT:-4106}"
echo ""
echo "Starting Reel Studio at http://localhost:${PORT}"
echo "Press Ctrl+C to stop."
echo ""
exec .venv/bin/python studio/server.py
