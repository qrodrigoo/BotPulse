#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "[BotPulse] Criando ambiente virtual..."
  python3 -m venv .venv
  source .venv/bin/activate
  pip install --upgrade pip
  pip install -r requirements.txt
  playwright install chromium
else
  source .venv/bin/activate
fi

if [ ! -f ".env" ]; then
  cp .env.example .env
fi

python app.py
