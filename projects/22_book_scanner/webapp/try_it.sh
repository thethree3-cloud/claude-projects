#!/usr/bin/env bash
# Run the web app on this computer only: http://localhost:8022  (keys and password come from .env; Ctrl+C stops it)
set -euo pipefail
cd "$(dirname "$0")"; ROOT="$(git rev-parse --show-toplevel)"
for n in GOOGLE_BOOKS_API_KEY BOOKSRUN_API_KEY SOLDCOMPS_API_KEY ANTHROPIC_API_KEY SCANNER_WEB_PASSWORD SCANNER_WEB_SECRET; do
  export "$n=$(grep -m1 "^$n=" "$ROOT/.env" | cut -d= -f2- | tr -d "\r\"'")"; done
export DATA_DIR="${DATA_DIR:-$HOME/.local/share/book-scanner}" HOST=127.0.0.1 PORT=8022 HTTPS=0
echo "Open http://localhost:8022"; exec "${PYTHON:-/home/t9/venv/bin/python}" web.py
