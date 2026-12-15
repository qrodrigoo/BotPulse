"""Orquestrador principal da fila de tarefas com suporte a timer e parada limpa."""

import asyncio
import logging
import random
import time

from taskpulse.browser import open_persistent_browser
from taskpulse.config import Settings
from taskpulse.modules.browse_watch import BotStoppedByUser, run_browse_watch_cycle
from taskpulse.notifier import TelegramNotifier
from taskpulse.storage import TaskStorage
from taskpulse.supabase_sync import SupabaseSync

logger = logging.getLogger(__name__)


async def run_once(
    settings: Settings,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Executa um ciclo único respeitando cotas, painel remoto e navegador CDP."""
    storage = TaskStorage(settings.db_path)
    notifier = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    supabase = SupabaseSync(settings.supabase_url, settings.supabase_anon_key, settings.device_id)

    if not await supabase.is_device_enabled():
        logger.info("PC '%s' está desativado pelo painel remoto.", settings.device_id)
        await supabase.send_heartbeat("Pausado pelo painel")
        return

    allowed, reason = storage.can_run_more(
        max_per_hour=settings.max_tasks_per_hour,
        max_per_day=settings.max_tasks_per_day,
    )
    if not allowed:
        logger.info("Execução pausada: %s", reason)
        await supabase.send_heartbeat(reason)
        await notifier.send(f"[BotPulse] Pausa automática: {reason}")
        return

    await supabase.send_heartbeat("Analisando tarefas")

    async with open_persistent_browser(
        profile_dir=settings.browser_profile_dir,
        headless=settings.headless,
        executable_path=settings.browser_executable_path or None,
    ) as context:
        if settings.enable_browse_watch:
            await run_browse_watch_cycle(
                context,
                settings,
                storage,
                notifier=notifier,
                supabase=supabase,
                stop_event=stop_event,
            )

    await supabase.send_heartbeat("Ocioso (aguardando próximo ciclo)")


async def run_loop(
    settings: Settings,
    max_runtime_minutes: int = 0,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Executa ciclos contínuos até atingir o tempo limite ou ser parado."""
    notifier = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    deadline = (time.monotonic() + max_runtime_minutes * 60) if max_runtime_minutes > 0 else None

    limit_msg = f" por {max_runtime_minutes} min" if max_runtime_minutes > 0 else " (contínuo)"
    await notifier.send(f"🤖 BotPulse iniciado{limit_msg}.")

    while True:
        if stop_event and stop_event.is_set():
            break
        if deadline and time.monotonic() >= deadline:
            logger.info("Tempo limite de %d min atingido. Encerrando.", max_runtime_minutes)
            await notifier.send(f"⏱️ BotPulse finalizado após {max_runtime_minutes} min conforme programado.")
            break

        try:
            await run_once(settings, stop_event=stop_event)
        except BotStoppedByUser:
            logger.info("Loop encerrado a pedido do usuário.")
            break
        except Exception as exc:
            logger.exception("Erro inesperado no ciclo: %s", exc)
            await notifier.send(f"🚨 Erro no ciclo do BotPulse: {exc}")

        if stop_event and stop_event.is_set():
            break

        jitter = random.randint(-15, 25)
        wait_seconds = max(15, settings.loop_interval_seconds + jitter)
        if deadline:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                continue
            wait_seconds = min(wait_seconds, max(1, int(remaining)))

        logger.info("Próxima verificação em %ds...", wait_seconds)
        for _ in range(wait_seconds):
            if stop_event and stop_event.is_set():
                break
            await asyncio.sleep(1)
