#!/usr/bin/env bash
# Start the FlowMusic API on macOS / Linux (development).
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
  echo "[1/2] Creating virtual environment..."
  python3 -m venv .venv
  .venv/bin/python -m pip install -q --upgrade pip
  .venv/bin/python -m pip install -q -e .
fi

if [ ! -f ".env" ]; then
  echo "[info] .env not found, copying .env.example"
  cp .env.example .env
  echo "[warn] Edit .env and set FLOWMUSIC_API_KEY before exposing this service."
fi

echo "Starting FlowMusic API on http://127.0.0.1:8000 ... dashboard at /"
exec .venv/bin/python -m flowmusic_api "$@"
