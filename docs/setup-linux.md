# Setup do Servidor Linux Mint XFCE (`centralrr`)

Guia enxuto para deixar o **Acer Aspire C20-820** pronto para rodar a automação com segurança e baixo consumo.

## 1. Acesso Remoto (para gerenciar do seu PC principal)

No terminal do `centralrr`:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y openssh-server git python3 python3-venv python3-pip sqlite3
sudo systemctl enable --now ssh
```

> **Dica:** Para acessar de qualquer lugar (inclusive pelo celular) sem abrir portas no roteador, instale o **Tailscale** no `centralrr`, no seu PC principal e no celular.

## 2. Otimização de Energia e Memória (All-in-One ~45W)

Como ele vai rodar como mini-servidor no Linux Mint XFCE:
- Nas configurações de energia do XFCE, desative a **suspensão automática** na tomada (pode deixar só o monitor desligar após 5–10 min para economizar energia).
- Se o PC tiver 4 GB de RAM, garanta que há pelo menos 2–4 GB de **swap** (ou `zram-tools`) para o Chromium nunca travar por falta de memória.

## 3. Instalação do Projeto

```bash
mkdir -p ~/projetos
cd ~/projetos
# Copie ou clone esta pasta para ~/projetos/taskpulse
cd taskpulse

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

# Instala apenas o Chromium do Playwright e dependências de sistema
playwright install chromium
playwright install-deps chromium
```

## 4. Configuração

```bash
cp .env.example .env
nano .env
```

Preencha os limites iniciais e, se quiser alertas no celular, o `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID`.

## 5. Ordem recomendada de testes no `centralrr`

```bash
# 1. Validar ambiente e banco
python main.py --check

# 2. Testar envio do bot no Telegram
python main.py --test-telegram

# 3. Abrir o navegador com tela para fazer login manual no TaskPulse e YouTube
python main.py --login

# 4. Rodar 1 ciclo em modo simulação (DRY_RUN=true no .env)
python main.py

# 5. Quando estiver tudo certo, mude DRY_RUN=false no .env e rode contínuo:
python main.py --loop
```

Você pode deixar o `--loop` rodando dentro de uma sessão `tmux` ou como serviço `systemd` para continuar ativo mesmo se fechar o terminal.
