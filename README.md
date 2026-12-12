# TaskPulse — Automação Organizada (Linux Mint XFCE)

Projeto modular e leve em **Python + Playwright** para organizar, monitorar e semi-automatizar tarefas de **aprovação instantânea** no TaskPulse (`Navegue e assista` e `Tarefas sociais`), pensado para rodar 24/7 com baixo consumo no **Acer Aspire C20-820 (`centralrr`)** com Linux Mint XFCE.

## Estratégia do Projeto

- **Foco inicial:** Tarefas de **Aprovação Instantânea** (`Navegue e assista` e `Tarefas sociais`), que não exigem envio manual de print.
- **Baixo consumo de RAM/CPU:** Apenas **1 instância leve do Chromium** com perfil persistente e fila sequencial (uma tarefa por vez), sem abrir dezenas de abas simultâneas.
- **Human-in-the-Loop:** Se surgir CAPTCHA, 2FA, login expirado ou verificação manual, o sistema **pausa e notifica no celular** (Telegram) em vez de tentar burlar proteções.
- **Controle de risco (*Rate Limit*):** Pausas aleatórias com ritmo humano e limites por hora/dia para proteger as contas.

## Estrutura de Pastas

```text
TaskPulse - Atividades/
├── docs/
│   ├── arquitetura.md      # Fluxo dos módulos, banco SQLite e regras de segurança
│   └── setup-linux.md      # Passo a passo para preparar o Acer (centralrr)
├── src/
│   └── taskpulse/
│       ├── __init__.py
│       ├── config.py       # Carregamento seguro do .env e limites
│       ├── storage.py      # SQLite local (histórico, cotas, ganhos)
│       ├── notifier.py     # Alertas via Telegram para os celulares
│       ├── browser.py      # Playwright leve com perfil persistente
│       ├── runner.py       # Orquestrador da fila e rate limiter
│       └── modules/
│           ├── __init__.py
│           ├── browse_watch.py  # Módulo: Navegue e assista
│           └── social.py        # Módulo: Tarefas sociais
├── main.py                 # Ponto de entrada (CLI)
├── requirements.txt
├── .env.example
└── .gitignore
```

## Primeiros Passos

1. Leia [docs/setup-linux.md](docs/setup-linux.md) para preparar o `centralrr` (SSH, Python, Playwright).
2. Copie `.env.example` para `.env` e preencha suas configurações locais (nunca suba o `.env` para o Git).
3. Rode primeiro em modo diagnóstico/simulação antes de habilitar execuções reais:

```bash
python main.py --check
```
