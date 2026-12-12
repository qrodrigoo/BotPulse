"""Ponto de entrada CLI para a automação TaskPulse."""

import argparse
import asyncio
from dataclasses import replace
import logging
from pathlib import Path
import sys

# Garante que 'src/' esteja no sys.path ao rodar diretamente via 'python main.py'
SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from taskpulse.browser import open_persistent_browser  # noqa: E402
from taskpulse.config import load_settings  # noqa: E402
from taskpulse.notifier import TelegramNotifier  # noqa: E402
from taskpulse.runner import run_loop, run_once  # noqa: E402
from taskpulse.storage import TaskStorage  # noqa: E402


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Automação leve para TaskPulse.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Valida configuração e banco SQLite sem abrir o navegador.",
    )
    parser.add_argument(
        "--test-telegram",
        action="store_true",
        help="Envia uma mensagem de teste para o seu Telegram.",
    )
    parser.add_argument(
        "--login",
        action="store_true",
        help="Abre o navegador com tela para você fazer login manual no perfil persistente.",
    )
    parser.add_argument(
        "--loop",
        action="store_true",
        help="Executa continuamente com intervalo entre verificações.",
    )
    return parser.parse_args()


def main() -> int:
    _setup_logging()
    args = parse_args()
    settings = load_settings()

    if args.check:
        storage = TaskStorage(settings.db_path)
        allowed, reason = storage.can_run_more(
            settings.max_tasks_per_hour,
            settings.max_tasks_per_day,
        )
        summary = storage.get_summary()
        print("Configuração carregada com sucesso:")
        print(f"  Surfing URL:    {settings.surfing_url}")
        print(f"  Dry-run:        {settings.dry_run}")
        print(f"  Headless:       {settings.headless}")
        print(f"  Browse & Watch: {settings.enable_browse_watch}")
        print(f"  Social Tasks:   {settings.enable_social_tasks}")
        print(f"  Telegram:       {'ativo' if settings.telegram_enabled else 'inativo'}")
        print(f"  Supabase:       {'ativo' if settings.supabase_enabled else 'inativo'} ({settings.device_id})")
        print(f"  SQLite DB:      {settings.db_path} (cota: {reason}, liberado={allowed})")
        print(
            f"  Resumo:         hoje={summary['today_count']} (${summary['today_usd']:.4f}) | "
            f"total={summary['total_count']} (${summary['total_usd']:.4f})"
        )
        return 0

    if args.test_telegram:
        notifier = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
        if not notifier.enabled:
            print("Telegram não configurado. Preencha TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID no .env.")
            return 1
        ok = asyncio.run(notifier.send("✅ Teste do TaskPulse: bot conectado com sucesso!"))
        print("Mensagem enviada!" if ok else "Falha ao enviar mensagem. Verifique token/chat_id.")
        return 0 if ok else 1

    if args.login:
        async def _manual_login() -> None:
            async with open_persistent_browser(
                settings.browser_profile_dir,
                headless=False,
                executable_path=settings.browser_executable_path or None,
            ) as ctx:
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                await page.goto(settings.hub_url, wait_until="domcontentloaded", timeout=30000)
                print("\n[TaskPulse] Navegador aberto para login manual.")
                print("Faça login no TaskPulse (e no YouTube/Google se precisar).")
                await asyncio.to_thread(input, "Quando terminar, pressione ENTER aqui para salvar e fechar...")

        asyncio.run(_manual_login())
        return 0

    if args.loop:
        asyncio.run(run_loop(settings))
        return 0

    asyncio.run(run_once(settings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
