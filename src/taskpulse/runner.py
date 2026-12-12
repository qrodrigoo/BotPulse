"""Orquestrador principal da fila de tarefas e controle de ritmo."""

import asyncio
import logging
import random

from taskpulse.browser import open_persistent_browser
from taskpulse.config import Settings
from taskpulse.modules.browse_watch import run_browse_watch_cycle
from taskpulse.modules.social import run_social_cycle
from taskpulse.notifier import TelegramNotifier
from taskpulse.storage import TaskStorage
from taskpulse.supabase_sync import SupabaseSync

logger = logging.getLogger(__name__)


async def run_once(settings: Settings) -> None:
    """Executa um ciclo único respeitando cotas, painel remoto e módulos habilitados."""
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
        await notifier.send(f"[TaskPulse] Pausa automática: {reason}")
        return

    await supabase.send_heartbeat("Verificando tarefas")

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
            )

        if settings.enable_social_tasks:
            delay = random.randint(settings.min_delay_seconds, settings.max_delay_seconds)
            logger.info("Aguardando %ss antes do próximo módulo...", delay)
            await asyncio.sleep(delay)
            await run_social_cycle(context, settings, storage)

    await supabase.send_heartbeat("Ocioso (aguardando próximo ciclo)")


async def run_loop(settings: Settings) -> None:
    """Executa ciclos contínuos com intervalo variável entre varreduras."""
    notifier = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    await notifier.send("🤖 TaskPulse iniciado em modo contínuo (--loop).")

    while True:
        try:
            await run_once(settings)
        except Exception as exc:
            logger.exception("Erro inesperado no ciclo: %s", exc)
            await notifier.send(f"🚨 Erro no ciclo do TaskPulse: {exc}")

        jitter = random.randint(-20, 40)
        wait_seconds = max(30, settings.loop_interval_seconds + jitter)
        logger.info("Próxima verificação em %ds...", wait_seconds)
        await asyncio.sleep(wait_seconds)
