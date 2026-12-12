# Arquitetura do Sistema — TaskPulse

## 1. Princípio de Leveza (Hardware: Acer Aspire C20-820)

O Acer Aspire C20-820 (~45W) é ótimo para rodar serviços contínuos, mas não deve rodar múltiplos navegadores pesados em paralelo. Por isso:
- **1 único perfil persistente do Chromium** (`data/browser_profile/`), evitando relogar a cada execução.
- **Execução sequencial em fila:** processa 1 tarefa por vez, liberando memória e fechando abas extras ao concluir.
- **SQLite local** (`data/taskpulse.db`): zero overhead de servidor de banco de dados.
- **Modo Headless opcional:** após autenticar manualmente no perfil uma primeira vez (com tela), o monitor pode rodar com consumo mínimo.

## 2. Fluxo dos Módulos

```text
[Agendador / Loop Principal]
        │
        ▼
[Monitor: taskpul.se/earning_hub/]
   ├── Navegue e assista (Aprovação Instantânea)
   └── Tarefas sociais (Aprovação Instantânea)
        │
        ▼
[Filtro & Rate Limiter (SQLite)]
   ├── Verifica cota diária/horária
   ├── Ignora tarefas abaixo do valor mínimo
   └── Pausa se detectar CAPTCHA / bloqueio -> [Notificador Telegram]
        │
        ▼
[Executor da Categoria]
   ├── browse_watch.py -> abre link, aguarda cronômetro, fecha aba
   └── social.py       -> executa ação permitida respeitando cota da rede
        │
        ▼
[Registro no SQLite + Resumo periódico no Telegram]
```

## 3. Papel dos Celulares

- **Alertas em tempo real:** bot do Telegram avisa quando:
  - Aparece CAPTCHA / verificação humana / login expirado (pausa automática).
  - Meta diária é atingida ou ocorre erro recorrente.
- **2FA e tarefas manuais:** se você quiser aproveitar tarefas de aprovação manual de maior valor (`$0.01-$0.25`) no futuro, o bot pode só te enviar o alerta com o link.

## 4. Segurança e Boas Práticas

1. **Nunca salvar senhas no código.** Use `.env` (ignorado pelo `.gitignore`) e prefira logar manualmente no perfil persistente do navegador.
2. **Troque a senha padrão do Linux** se ela já foi compartilhada em algum lugar e use **chave SSH** para acessar o `centralrr`.
3. **Limites conservadores:** comece com poucas ações por hora e aumente só depois de observar estabilidade.
