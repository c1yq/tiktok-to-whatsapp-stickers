#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x "venv/bin/python" ]; then
  echo "Creating virtual environment and installing dependencies..."
  python3 -m venv venv
  venv/bin/pip install -r requirements.txt
  venv/bin/playwright install chromium
fi

venv/bin/python run.py
