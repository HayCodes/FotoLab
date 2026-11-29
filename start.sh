#!/usr/bin/env bash
# Start Passport Studio: backend on :8000, web app on :3000. Ctrl-C stops both.
# First run installs everything (Python venv + npm packages).
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x backend/.venv/bin/uvicorn ]; then
  echo "Setting up the Python backend (first run)…"
  python3 -m venv backend/.venv
  backend/.venv/bin/pip install -q -r backend/requirements.txt
fi
if [ ! -d frontend/node_modules ]; then
  echo "Installing web app packages (first run)…"
  npm --prefix frontend install --silent
fi
[ -f frontend/.env.local ] || cp frontend/.env.example frontend/.env.local 2>/dev/null || true

trap 'kill 0' EXIT INT TERM
(cd backend && .venv/bin/uvicorn main:app --port 8000) &
npm --prefix frontend run dev -- -p 3000 &
echo "Passport Studio: open http://localhost:3000"
wait
