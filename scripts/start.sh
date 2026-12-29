#!/usr/bin/env bash
set -euo pipefail

PY="backend/.venv/bin/python"
[ -x "$PY" ] || PY="python3"

(cd backend && "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port 8000) &
BACK_PID=$!
(cd frontend && npm run dev) &
FRONT_PID=$!

trap "kill $BACK_PID $FRONT_PID 2>/dev/null || true" EXIT
wait
