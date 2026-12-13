#!/usr/bin/env bash
set -e

PROJECT_DIR="$HOME/BotPulse"
cd "$PROJECT_DIR"

echo "[1/4] Instalando ferramentas do sistema (xdotool, tesseract OCR, tk)..."
sudo apt update
sudo apt install -y xdotool tesseract-ocr tesseract-ocr-por python3-tk scrot

echo "[2/4] Preparando ambiente Python em $PROJECT_DIR/.venv..."
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

echo "[3/4] Garantindo permissão de execução..."
chmod +x "$PROJECT_DIR/start.sh"

echo "[4/4] Criando apenas o botão clicável na Área de Trabalho..."
DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Área de Trabalho")"
mkdir -p "$DESKTOP_DIR"

LAUNCHER_PATH="$DESKTOP_DIR/Iniciar-TaskPulse.desktop"
cat > "$LAUNCHER_PATH" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=Iniciar TaskPulse
Comment=Inicia a automação TaskPulse (visão de tela + mouse/teclado)
Exec=xfce4-terminal --hold -e "bash -c '$PROJECT_DIR/start.sh'"
Icon=utilities-terminal
Terminal=false
Categories=Utility;
EOF

chmod +x "$LAUNCHER_PATH"
echo "Pronto! Tudo organizado em $PROJECT_DIR e botão criado em $LAUNCHER_PATH"
