"""Orquestrador principal da fila de tarefas (visão de tela + mouse/teclado)."""

import asyncio
import logging
import random

from taskpulse.config import Settings
from taskpulse.modules.desktop_surfing import BotStoppedByUser, run_desktop_surfing_cycle
from taskpulse.notifier import TelegramNotifier
from taskpulse.storage import TaskStorage
from taskpulse.supabase_sync import SupabaseSync

logger = logging.getLogger(__name__)


async def run_once(settings: Settings) -> None:
    """Executa um ciclo único respeitando cotas, painel remoto e visão de tela."""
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

    await supabase.send_heartbeat("Analisando tela e tarefas")

    if settings.enable_browse_watch:
        await run_desktop_surfing_cycle(
            settings,
            storage,
            notifier=notifier,
            supabase=supabase,
        )

    await supabase.send_heartbeat("Ocioso (aguardando próximo ciclo)")


async def run_loop(settings: Settings) -> None:
    """Executa ciclos contínuos com intervalo variável entre varreduras."""
    notifier = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    await notifier.send("🤖 TaskPulse iniciado (visão de tela + mouse/teclado).")

    while True:
        try:
            await run_once(settings)
        except BotStoppedByUser:
            logger.info("Loop encerrado a pedido do usuário.")
            break
        except Exception as exc:
            logger.exception("Erro inesperado no ciclo: %s", exc)
            await notifier.send(f"🚨 Erro no ciclo do TaskPulse: {exc}")

        jitter = random.randint(2, 12)
        wait_seconds = max(8, settings.min_delay_seconds + jitter)
        logger.info("Próxima verificação em %ds...", wait_seconds)
        await asyncio.sleep(wait_seconds)
