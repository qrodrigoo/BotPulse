"""Módulo 'Instagram - Curtidas' (https://taskpul.se/tasks/social/ig-likes).

Fluxo:
1. Abre https://taskpul.se/tasks/social/ig-likes no Chromium real (com extensão ativa).
2. Verifica CAPTCHA, libera 'Cancel and Hide' se houver e respeita cooldown.
3. Clica em 'Start' em um post elegível.
4. Na aba do Instagram, clica no ícone de coração (Like/Curtir) do POST (ignora a barra lateral).
5. Confirma que o coração ficou vermelho ('Unlike' / 'Descurtir').
6. Aguarda ~5 segundos e fecha a aba para a extensão confirmar.
"""

import asyncio
from dataclasses import dataclass
import logging
import random
import re
from typing import Any

from taskpulse.config import Settings
from taskpulse.modules.browse_watch import (
    BotStoppedByUser,
    _handle_captcha_if_present,
    parse_reward_usd,
)
from taskpulse.modules.social_ig_comments import _cancel_and_hide_if_in_progress
from taskpulse.modules.social_ig_followers import _read_page_cooldown
from taskpulse.notifier import TelegramNotifier
from taskpulse.storage import TaskStorage
from taskpulse.supabase_sync import SupabaseSync

logger = logging.getLogger(__name__)

IG_LIKES_URL = "https://taskpul.se/tasks/social/ig-likes"


@dataclass(frozen=True)
class IgLikeTask:
    """Representa uma linha da tabela de curtidas do Instagram."""

    title: str
    post_url: str
    reward_usd: float


async def _extract_ig_like_tasks(page: Any) -> list[tuple[IgLikeTask, Any]]:
    rows = page.locator("table tbody tr")
    count = await rows.count()
    found: list[tuple[IgLikeTask, Any]] = []

    for idx in range(count):
        row = rows.nth(idx)
        try:
            row_text = (await row.inner_text()).strip()
        except Exception:
            continue
        if not row_text:
            continue

        start_btn = row.locator("button, a").filter(
            has_text=re.compile(r"^\s*(Start|Iniciar)\s*$", re.IGNORECASE)
        ).first
        if await start_btn.count() == 0:
            continue

        reward = parse_reward_usd(row_text) or 0.0008
        lines = [ln.strip() for ln in row_text.splitlines() if ln.strip()]
        title = lines[0] if lines else f"IG Like #{idx}"
        post_url = next((ln for ln in lines if "instagram.com/" in ln.lower()), "")
        found.append((IgLikeTask(title=title, post_url=post_url, reward_usd=reward), start_btn))

    return found


async def _is_post_liked(ig_page: Any) -> bool:
    """Verifica se o coração PRINCIPAL do post (grande, >=20px) ficou vermelho.

    Ignora a barra lateral (left <= 15%) e corações pequenos de comentários (~12px).
    """
    try:
        return bool(
            await ig_page.evaluate(
                """() => {
                    const svgs = Array.from(document.querySelectorAll('svg[aria-label="Unlike"], svg[aria-label="Descurtir"]'));
                    return svgs.some(svg => {
                        const r = svg.getBoundingClientRect();
                        return r.width >= 20 && r.height >= 20 && r.left > window.innerWidth * 0.15;
                    });
                }"""
            )
        )
    except Exception:
        return False


async def _like_and_confirm(ig_page: Any) -> str:
    """Clica no coração PRINCIPAL do post (>=20px, maior visível) e confirma vermelho.

    Retorna 'liked', 'already' ou 'not_found'.
    """
    if await _is_post_liked(ig_page):
        return "already"

    clicked = False
    try:
        clicked = bool(
            await ig_page.evaluate(
                """() => {
                    const svgs = Array.from(document.querySelectorAll('svg[aria-label="Like"], svg[aria-label="Curtir"]'));
                    const candidates = svgs
                        .map(svg => ({ svg, r: svg.getBoundingClientRect() }))
                        .filter(({ r }) => r.width >= 20 && r.height >= 20 && r.left > window.innerWidth * 0.15)
                        .sort((a, b) => (b.r.width * b.r.height) - (a.r.width * a.r.height));
                    if (!candidates.length) return false;
                    const target = candidates[0].svg;
                    const clickable = target.closest('button, [role="button"]') || target;
                    clickable.click();
                    return true;
                }"""
            )
        )
    except Exception:
        clicked = False

    if not clicked:
        return "not_found"

    # Aguarda o coração ficar vermelho ('Unlike' / 'Descurtir')
    for _ in range(10):
        await asyncio.sleep(0.6)
        if await _is_post_liked(ig_page):
            return "liked"

    return "not_found"


async def run_ig_likes_cycle(
    context: Any,
    settings: Settings,
    storage: TaskStorage,
    max_per_hour: int = 10,
    notifier: TelegramNotifier | None = None,
    supabase: SupabaseSync | None = None,
    stop_event: asyncio.Event | None = None,
) -> tuple[str, int]:
    """Executa 1 tarefa em ig-likes.

    Retorna (resultado, cooldown_extra_s).
    """
    list_page = next(
        (p for p in context.pages if "taskpul.se/tasks/social/ig-likes" in (p.url or "").lower()),
        context.pages[0] if context.pages else await context.new_page(),
    )
    await list_page.bring_to_front()
    logger.info("[IG Likes] Abrindo: %s", IG_LIKES_URL)
    await list_page.goto(IG_LIKES_URL, wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(random.uniform(1.8, 2.8))

    if not await _handle_captcha_if_present(list_page, notifier, supabase, stop_event=stop_event):
        return "skipped", 0

    await _cancel_and_hide_if_in_progress(list_page)

    cooldown = await _read_page_cooldown(list_page)
    if cooldown and cooldown > 0:
        wait_extra = cooldown + random.randint(2, 5)
        logger.info("[IG Likes] Cooldown detectado: %ds (aguardando %ds).", cooldown, wait_extra)
        return "cooldown", wait_extra

    candidates = await _extract_ig_like_tasks(list_page)
    logger.info("[IG Likes] Posts encontrados: %d", len(candidates))

    if not candidates:
        await list_page.reload(wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(2.0)
        candidates = await _extract_ig_like_tasks(list_page)
        if not candidates:
            return "empty", 0

    task, start_btn = candidates[0]

    allowed, reason = storage.can_run_more(
        max_per_hour=max_per_hour,
        max_per_day=settings.max_tasks_per_day,
        category_prefix="social:ig_likes",
    )
    if not allowed:
        logger.info("[IG Likes] Pausa por cota: %s", reason)
        if notifier:
            await notifier.send(f"[BotPulse Social] {reason}")
        return "quota", 0

    if settings.dry_run:
        logger.info("[IG Likes][DRY-RUN] Simulando curtir '%s' ($%.4f | %s)", task.title, task.reward_usd, task.post_url)
        storage.record_task("social:ig_likes", "dry_run", task.reward_usd, details=task.post_url)
        return "dry_run", 0

    ig_page = None
    try:
        logger.info("[IG Likes] Iniciando '%s' ($%.4f)...", task.title, task.reward_usd)
        async with context.expect_page(timeout=15000) as new_page_info:
            await start_btn.click(timeout=10000)

        ig_page = await new_page_info.value
        await ig_page.wait_for_load_state("domcontentloaded", timeout=25000)
        await ig_page.bring_to_front()
        await asyncio.sleep(random.uniform(2.5, 4.0))

        result = await _like_and_confirm(ig_page)
        if result == "not_found":
            logger.warning("[IG Likes] Coração de curtir não encontrado/confirmado em '%s'. Fechando e ocultando.", task.title)
            await ig_page.close()
            await list_page.bring_to_front()
            await _cancel_and_hide_if_in_progress(list_page)
            storage.record_task("social:ig_likes", "skipped", 0.0, details="Coração Like ausente")
            return "skipped", 0

        hold = round(random.uniform(4.5, 6.5), 1)
        status_label = "já curtido" if result == "already" else "curtido"
        logger.info("[IG Likes] Post %s (coração vermelho)! Aguardando %.1fs e fechando aba...", status_label, hold)
        await asyncio.sleep(hold)

        await ig_page.close()
        await list_page.bring_to_front()
        await asyncio.sleep(2.0)

        # Se a extensão não confirmou e a barra amarela 'Task in progress...' ficou ali,
        # clica em 'Cancel and Hide' e segue a vida sem esperar 150s.
        if await _cancel_and_hide_if_in_progress(list_page):
            logger.info("[IG Likes] Extensão não confirmou '%s'; tarefa cancelada e ocultada.", task.title)
            storage.record_task("social:ig_likes", "skipped", 0.0, details="Cancel and Hide após curtir")
            return "skipped", 0

        storage.record_task(
            category="social:ig_likes",
            status="completed",
            reward_usd=task.reward_usd,
            details=f"{task.post_url} ({status_label})",
        )
        if supabase:
            await supabase.log_task(
                category="social:ig_likes",
                status="completed",
                reward_usd=task.reward_usd,
                title=task.title,
                details=status_label,
            )
        if notifier:
            summary = storage.get_summary()
            await notifier.send(
                "\n".join(
                    [
                        "❤️ Tarefa Social concluída (IG Curtidas)",
                        f"📌 {task.title} ({status_label})",
                        f"💵 Valor: ${task.reward_usd:.4f}",
                        f"📊 Hoje: {summary['today_count']} tarefas | ${summary['today_usd']:.4f}",
                        f"🏆 Total geral: {summary['total_count']} tarefas | ${summary['total_usd']:.4f}",
                    ]
                )
            )
        await asyncio.sleep(1.5)
        post_cd = await _read_page_cooldown(list_page)
        return "completed", (post_cd + random.randint(2, 5)) if post_cd else 0

    except BotStoppedByUser:
        raise
    except Exception as exc:
        logger.warning("[IG Likes] Erro na tarefa '%s': %s", task.title, exc)
        if ig_page:
            try:
                await ig_page.close()
            except Exception:
                pass
        await list_page.bring_to_front()
        await _cancel_and_hide_if_in_progress(list_page)
        storage.record_task("social:ig_likes", "failed", 0.0, details=str(exc))
        return "skipped", 0
