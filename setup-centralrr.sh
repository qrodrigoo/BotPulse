#!/usr/bin/env bash
set -e

PROJECT_DIR="$HOME/BotPulse"
cd "$PROJECT_DIR"

echo "[1/4] Instalando dependências do sistema (python3-tk, chromium)..."
sudo apt update
sudo apt install -y python3-tk python3-venv python3-pip

echo "[2/4] Preparando ambiente Python em $PROJECT_DIR/.venv..."
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
playwright install chromium

echo "[3/4] Garantindo permissão de execução..."
chmod +x "$PROJECT_DIR/start.sh"
git config core.fileMode false || true

echo "[4/4] Criando apenas o botão clicável do App na Área de Trabalho..."
DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Área de Trabalho")"
mkdir -p "$DESKTOP_DIR"

LAUNCHER_PATH="$DESKTOP_DIR/Iniciar-TaskPulse.desktop"
cat > "$LAUNCHER_PATH" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=BotPulse App
Comment=Abre o painel visual do BotPulse (TaskPulse)
Exec=bash -c '$PROJECT_DIR/start.sh'
Icon=utilities-terminal
Terminal=false
Categories=Utility;
EOF

chmod +x "$LAUNCHER_PATH"
echo "Pronto! Tudo organizado em $PROJECT_DIR e ícone do App criado em $LAUNCHER_PATH"
