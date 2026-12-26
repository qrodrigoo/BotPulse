"""Orquestrador principal da fila de tarefas com suporte a timer e parada limpa."""

import asyncio
import logging
import random
import time

from taskpulse.browser import open_persistent_browser
from taskpulse.config import Settings
from taskpulse.modules.browse_watch import BotStoppedByUser, run_browse_watch_cycle
from taskpulse.modules.social_ig_comments import run_ig_comments_cycle
from taskpulse.modules.social_ig_followers import run_ig_followers_cycle
from taskpulse.modules.social_ig_likes import run_ig_likes_cycle
from taskpulse.modules.social_le_likes import run_le_likes_cycle
from taskpulse.notifier import TelegramNotifier
from taskpulse.storage import TaskStorage
from taskpulse.supabase_sync import SupabaseSync

logger = logging.getLogger(__name__)


async def run_once(
    settings: Settings,
    stop_event: asyncio.Event | None = None,
) -> int:
    """Executa um ciclo único de Sites/Visualizações e retorna tarefas processadas."""
    storage = TaskStorage(settings.db_path)
    notifier = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    supabase = SupabaseSync(settings.supabase_url, settings.supabase_anon_key, settings.device_id)

    if not await supabase.is_device_enabled():
        logger.info("PC '%s' está desativado pelo painel remoto.", settings.device_id)
        await supabase.send_heartbeat("Pausado pelo painel")
        return -1

    allowed, reason = storage.can_run_more(
        max_per_hour=settings.max_tasks_per_hour,
        max_per_day=settings.max_tasks_per_day,
        category_prefix="browse_watch:",
    )
    if not allowed:
        logger.info("Execução de Sites pausada: %s", reason)
        await supabase.send_heartbeat(reason)
        return 0

    await supabase.send_heartbeat("Analisando tarefas")

    processed = 0
    async with open_persistent_browser(
        profile_dir=settings.browser_profile_dir,
        headless=settings.headless,
        executable_path=settings.browser_executable_path or None,
    ) as context:
        if settings.enable_browse_watch:
            processed = await run_browse_watch_cycle(
                context,
                settings,
                storage,
                notifier=notifier,
                supabase=supabase,
                stop_event=stop_event,
            )

    await supabase.send_heartbeat("Ocioso (aguardando próximo ciclo)")
    return processed


async def run_loop(
    settings: Settings,
    max_runtime_minutes: int = 0,
    stop_event: asyncio.Event | None = None,
    fallback_social_queue: list[str] | None = None,
    social_max_per_hour: int = 10,
) -> None:
    """Executa Sites/Visualizações; se acabar, pula automaticamente para Tarefas Sociais."""
    notifier = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    storage = TaskStorage(settings.db_path)
    supabase = SupabaseSync(settings.supabase_url, settings.supabase_anon_key, settings.device_id)
    deadline = (time.monotonic() + max_runtime_minutes * 60) if max_runtime_minutes > 0 else None

    social_queue = [k for k in (fallback_social_queue or []) if k]
    social_idx = 0
    social_skips = 0
    social_labels = {
        "ig_comments": "IG Comentários",
        "ig_followers": "IG Seguidores",
        "ig_likes": "IG Curtidas",
        "le_likes": "LinkedIn Curtidas",
    }

    limit_msg = f" por {max_runtime_minutes} min" if max_runtime_minutes > 0 else " (contínuo)"
    fb_msg = (
        f" | Fallback social: {' → '.join(social_labels[k] for k in social_queue)}"
        if social_queue
        else ""
    )
    await notifier.send(f"🤖 BotPulse iniciado{limit_msg}{fb_msg}.")

    while True:
        if stop_event and stop_event.is_set():
            break
        if deadline and time.monotonic() >= deadline:
            logger.info("Tempo limite de %d min atingido. Encerrando.", max_runtime_minutes)
            await notifier.send(f"⏱️ BotPulse finalizado após {max_runtime_minutes} min conforme programado.")
            break

        processed = 0
        try:
            processed = await run_once(settings, stop_event=stop_event)
        except BotStoppedByUser:
            logger.info("Loop encerrado a pedido do usuário.")
            break
        except Exception as exc:
            logger.exception("Erro inesperado no ciclo: %s", exc)
            await notifier.send(f"🚨 Erro no ciclo do BotPulse: {exc}")

        if stop_event and stop_event.is_set():
            break

        # Se não houver tarefas de Sites/Visualizações e houver fallback social selecionado,
        # pula imediatamente para a próxima Tarefa Social!
        cooldown_wait = 0
        if processed == 0 and social_queue:
            action = social_queue[social_idx]
            logger.info("Sem sites disponíveis! Pulando para Tarefa Social: %s...", social_labels[action])
            try:
                async with open_persistent_browser(
                    profile_dir=settings.browser_profile_dir,
                    headless=False,
                    executable_path=settings.browser_executable_path or None,
                ) as context:
                    if action == "ig_comments":
                        status, cooldown_wait = await run_ig_comments_cycle(
                            context, settings, storage, max_per_hour=social_max_per_hour,
                            notifier=notifier, supabase=supabase, stop_event=stop_event,
                        )
                    elif action == "ig_followers":
                        status, cooldown_wait = await run_ig_followers_cycle(
                            context, settings, storage, max_per_hour=social_max_per_hour,
                            notifier=notifier, supabase=supabase, stop_event=stop_event,
                        )
                    elif action == "ig_likes":
                        status, cooldown_wait = await run_ig_likes_cycle(
                            context, settings, storage, max_per_hour=social_max_per_hour,
                            notifier=notifier, supabase=supabase, stop_event=stop_event,
                        )
                    else:
                        status, cooldown_wait = await run_le_likes_cycle(
                            context, settings, storage, max_per_hour=social_max_per_hour,
                            notifier=notifier, supabase=supabase, stop_event=stop_event,
                        )

                if status == "completed":
                    social_skips = 0
                elif status == "skipped":
                    social_skips += 1
                    logger.info(
                        "[Social Fallback] %s pulado (%d/5 seguidos).",
                        social_labels[action],
                        social_skips,
                    )
                    if social_skips >= 5 and len(social_queue) > 1:
                        next_idx = (social_idx + 1) % len(social_queue)
                        msg = f"⏭️ 5 pulos em {social_labels[action]}. Mudando para {social_labels[social_queue[next_idx]]}!"
                        logger.info("[Social Fallback] %s", msg)
                        await notifier.send(f"[BotPulse] {msg}")
                        social_idx = next_idx
                        social_skips = 0
                elif status == "empty" and len(social_queue) > 1:
                    next_idx = (social_idx + 1) % len(social_queue)
                    social_idx = next_idx
                    social_skips = 0
            except BotStoppedByUser:
                logger.info("Loop encerrado a pedido do usuário.")
                break
            except Exception as exc:
                logger.exception("Erro no fallback social (%s): %s", action, exc)

        jitter = random.randint(-10, 20)
        base_wait = 35 if (processed == 0 and social_queue) else settings.loop_interval_seconds
        wait_seconds = cooldown_wait if cooldown_wait > 0 else max(15, base_wait + jitter)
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


async def run_social_loop(
    settings: Settings,
    enable_ig_comments: bool = True,
    enable_ig_followers: bool = True,
    enable_ig_likes: bool = True,
    enable_le_likes: bool = True,
    max_per_hour: int = 10,
    max_runtime_minutes: int = 0,
    max_consecutive_skips: int = 5,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Executa fila rotativa de Tarefas Sociais com troca automática após 5 pulos seguidos."""
    storage = TaskStorage(settings.db_path)
    notifier = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    supabase = SupabaseSync(settings.supabase_url, settings.supabase_anon_key, settings.device_id)
    deadline = (time.monotonic() + max_runtime_minutes * 60) if max_runtime_minutes > 0 else None

    queue: list[str] = []
    if enable_ig_comments:
        queue.append("ig_comments")
    if enable_ig_followers:
        queue.append("ig_followers")
    if enable_ig_likes:
        queue.append("ig_likes")
    if enable_le_likes:
        queue.append("le_likes")

    if not queue:
        logger.warning("[Social] Nenhuma ação social selecionada.")
        return

    labels = {
        "ig_comments": "IG Comentários",
        "ig_followers": "IG Seguidores",
        "ig_likes": "IG Curtidas",
        "le_likes": "LinkedIn Curtidas",
    }
    current_idx = 0
    consecutive_skips = 0

    limit_msg = f" por {max_runtime_minutes} min" if max_runtime_minutes > 0 else " (contínuo)"
    await notifier.send(
        f"💬 BotPulse Social iniciado{limit_msg} | Fila: {' → '.join(labels[k] for k in queue)}"
    )

    while True:
        if stop_event and stop_event.is_set():
            break
        if deadline and time.monotonic() >= deadline:
            logger.info("[Social] Tempo limite de %d min atingido.", max_runtime_minutes)
            await notifier.send(f"⏱️ BotPulse Social finalizado após {max_runtime_minutes} min.")
            break

        action = queue[current_idx]
        cooldown_wait = 0

        try:
            if not await supabase.is_device_enabled():
                logger.info("[Social] PC desativado pelo painel remoto.")
                await supabase.send_heartbeat("Pausado pelo painel")
                status = "paused"
            else:
                await supabase.send_heartbeat(f"Social: {labels[action]}")
                async with open_persistent_browser(
                    profile_dir=settings.browser_profile_dir,
                    headless=False,
                    executable_path=settings.browser_executable_path or None,
                ) as context:
                    if action == "ig_comments":
                        status, cooldown_wait = await run_ig_comments_cycle(
                            context,
                            settings,
                            storage,
                            max_per_hour=max_per_hour,
                            notifier=notifier,
                            supabase=supabase,
                            stop_event=stop_event,
                        )
                    elif action == "ig_followers":
                        status, cooldown_wait = await run_ig_followers_cycle(
                            context,
                            settings,
                            storage,
                            max_per_hour=max_per_hour,
                            notifier=notifier,
                            supabase=supabase,
                            stop_event=stop_event,
                        )
                    elif action == "ig_likes":
                        status, cooldown_wait = await run_ig_likes_cycle(
                            context,
                            settings,
                            storage,
                            max_per_hour=max_per_hour,
                            notifier=notifier,
                            supabase=supabase,
                            stop_event=stop_event,
                        )
                    else:
                        status, cooldown_wait = await run_le_likes_cycle(
                            context,
                            settings,
                            storage,
                            max_per_hour=max_per_hour,
                            notifier=notifier,
                            supabase=supabase,
                            stop_event=stop_event,
                        )
                await supabase.send_heartbeat("Ocioso (Social)")

            if status == "completed":
                consecutive_skips = 0
            elif status == "skipped":
                consecutive_skips += 1
                logger.info(
                    "[Social] %s pulado (%d/%d seguidos).",
                    labels[action],
                    consecutive_skips,
                    max_consecutive_skips,
                )
                if consecutive_skips >= max_consecutive_skips and len(queue) > 1:
                    next_idx = (current_idx + 1) % len(queue)
                    msg = (
                        f"⏭️ {max_consecutive_skips} pulos/erros seguidos em {labels[action]}. "
                        f"Mudando para {labels[queue[next_idx]]}!"
                    )
                    logger.info("[Social] %s", msg)
                    await notifier.send(f"[BotPulse Social] {msg}")
                    current_idx = next_idx
                    consecutive_skips = 0
            elif status == "empty" and len(queue) > 1:
                next_idx = (current_idx + 1) % len(queue)
                msg = f"📭 Sem tarefas em {labels[action]}. Mudando para {labels[queue[next_idx]]}!"
                logger.info("[Social] %s", msg)
                await notifier.send(f"[BotPulse Social] {msg}")
                current_idx = next_idx
                consecutive_skips = 0

        except BotStoppedByUser:
            logger.info("[Social] Loop encerrado pelo usuário.")
            break
        except Exception as exc:
            logger.exception("[Social] Erro inesperado no ciclo: %s", exc)
            await notifier.send(f"🚨 Erro no BotPulse Social: {exc}")

        if stop_event and stop_event.is_set():
            break

        wait_seconds = cooldown_wait if cooldown_wait > 0 else random.randint(18, 40)
        if deadline:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                continue
            wait_seconds = min(wait_seconds, max(1, int(remaining)))

        logger.info("[Social] Aguardando %ds antes do próximo ciclo (%s)...", wait_seconds, labels[queue[current_idx]])
        for _ in range(wait_seconds):
            if stop_event and stop_event.is_set():
                break
            await asyncio.sleep(1)
