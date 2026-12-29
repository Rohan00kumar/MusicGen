#!/usr/bin/env bash
set -euo pipefail

echo "=== AutoTune AI Studio Setup (Linux) ==="
command -v python3 >/dev/null || { echo "Python 3.11+ required"; exit 1; }
command -v node >/dev/null || { echo "Node.js 20+ required"; exit 1; }

if ! command -v ffmpeg >/dev/null; then
  echo "WARNING: FFmpeg not found. Install with: sudo apt install ffmpeg"
fi

[ -f .env ] || cp .env.example .env

(
  cd backend
  [ -d .venv ] || python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt
  .venv/bin/alembic upgrade head
)

(
  cd frontend
  npm install
)

echo "Hardware check:"
backend/.venv/bin/python -c "import sys, json; sys.path.insert(0, 'backend'); from app.config import detect_hardware; print(json.dumps(detect_hardware(), indent=2))"
echo "Setup complete! Run ./scripts/start.sh to start."
