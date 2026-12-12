#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "[TaskPulse] Criando ambiente virtual..."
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
  echo "[TaskPulse] Arquivo .env criado a partir do .env.example. Preencha suas chaves antes de rodar."
  exit 1
fi

echo "[TaskPulse] Iniciando automação em modo contínuo..."
python main.py --loop
