#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ ! -d .venv ]]; then
  python3 -m venv .venv
fi
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
[[ -f .env ]] || cp .env.example .env
./scripts/check-ffmpeg.sh
alembic upgrade head

uvicorn backend.main:app --host 127.0.0.1 --port 8765 --reload &
API_PID=$!
trap 'kill "$API_PID" 2>/dev/null || true' EXIT INT TERM

cd desktop
[[ -d node_modules ]] || npm install --no-audit --no-fund
npm run dev
