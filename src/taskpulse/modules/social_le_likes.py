"""Módulo 'LinkedIn - Curtidas' (https://taskpul.se/tasks/social/le-likes).

Fluxo:
1. Abre https://taskpul.se/tasks/social/le-likes no Chromium real (funciona em qualquer zoom).
2. Verifica CAPTCHA, libera 'Cancel and Hide' se houver e respeita cooldown.
3. Clica em 'Start' em um post elegível.
4. Na aba do LinkedIn, clica no botão Like/Gostar do post.
5. Confirma que ficou ativo/azul (aria-pressed='true' ou classe ativa).
6. Aguarda ~5 segundos, fecha a aba e checa 'Cancel and Hide'.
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

LE_LIKES_URL = "https://taskpul.se/tasks/social/le-likes"


@dataclass(frozen=True)
class LeLikeTask:
    """Representa uma linha da tabela de curtidas do LinkedIn."""

    title: str
    post_url: str
    reward_usd: float


async def _extract_le_like_tasks(page: Any) -> list[tuple[LeLikeTask, Any]]:
    rows = page.locator("table tbody tr")
    count = await rows.count()
    found: list[tuple[LeLikeTask, Any]] = []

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

        reward = parse_reward_usd(row_text) or 0.0056
        lines = [ln.strip() for ln in row_text.splitlines() if ln.strip()]
        title = lines[0] if lines else f"LinkedIn Like #{idx}"
        post_url = next((ln for ln in lines if "linkedin.com/" in ln.lower()), "")
        found.append((LeLikeTask(title=title, post_url=post_url, reward_usd=reward), start_btn))

    return found


async def _is_post_liked(li_page: Any) -> bool:
    """Verifica se o botão Like/Gostar do post está ativo (azul / aria-pressed='true')."""
    try:
        return bool(
            await li_page.evaluate(
                """() => {
                    const root = document.querySelector('section[aria-label="Primary content"]') || document.querySelector('main') || document.body;
                    const btns = Array.from(root.querySelectorAll('button, [role="button"]'));
                    return btns.some(btn => {
                        const r = btn.getBoundingClientRect();
                        if (r.width === 0 || r.height === 0) return false;
                        const label = (btn.getAttribute('aria-label') || '').toLowerCase();
                        const pressed = btn.getAttribute('aria-pressed') === 'true';
                        const cls = (btn.className || '').toString().toLowerCase();
                        if (label.includes('comment') || label.includes('repost') || label.includes('share') || label.includes('send')) return false;
                        const isLikeBtn =
                            label.includes('like') ||
                            label.includes('gostar') ||
                            label.includes('curtir') ||
                            label.includes('reaction button state') ||
                            cls.includes('react-button__trigger');
                        if (!isLikeBtn) return false;
                        return (
                            pressed ||
                            label.startsWith('unreact') ||
                            label.startsWith('unlike') ||
                            label.includes('remover') ||
                            label.includes('reaction button state: like') ||
                            label.includes('reaction button state: love')
                        );
                    });
                }"""
            )
        )
    except Exception:
        return False


async def _like_and_confirm(li_page: Any, max_wait_seconds: int = 35) -> str:
    """Rola se preciso, aguarda o LinkedIn carregar (até 35s), clica no Like e confirma azul.

    Retorna 'liked', 'already' ou 'not_found'.
    """
    clicked = False
    waited = 0
    while waited < max_wait_seconds:
        if await _is_post_liked(li_page):
            return "already"

        try:
            clicked = bool(
                await li_page.evaluate(
                    """() => {
                        const root = document.querySelector('section[aria-label="Primary content"]') || document.querySelector('main') || document.body;
                        const btns = Array.from(root.querySelectorAll('button, [role="button"]'));
                        const target = btns.find(btn => {
                            const r = btn.getBoundingClientRect();
                            if (r.width === 0 || r.height === 0) return false;
                            const label = (btn.getAttribute('aria-label') || '').toLowerCase();
                            const cls = (btn.className || '').toString().toLowerCase();
                            const txt = (btn.innerText || '').trim().toLowerCase();
                            if (
                                label.includes('comment') ||
                                label.includes('repost') ||
                                label.includes('share') ||
                                label.includes('send') ||
                                label.includes('who reacted') ||
                                label.includes('reactions') ||
                                label.includes('view ') ||
                                label.includes('follow')
                            ) return false;
                            return (
                                cls.includes('react-button__trigger') ||
                                label.includes('reaction button state') ||
                                label.startsWith('react like') ||
                                label.startsWith('reagir gostar') ||
                                label.includes('like this post') ||
                                txt === 'like' ||
                                txt === 'gostar'
                            );
                        });
                        if (!target) return false;
                        target.scrollIntoView({ block: 'center' });
                        target.click();
                        return true;
                    }"""
                )
            )
        except Exception:
            clicked = False

        if clicked:
            break

        # Rola para baixo em posts longos para revelar a barra de reação
        try:
            await li_page.evaluate("() => window.scrollBy(0, 450)")
        except Exception:
            pass

        await asyncio.sleep(2.0)
        waited += 2

    if not clicked:
        try:
            sample = await li_page.evaluate(
                """() => {
                    const root = document.querySelector('section[aria-label="Primary content"]') || document.querySelector('main') || document.body;
                    return Array.from(root.querySelectorAll('button, [role="button"]'))
                        .map(b => ({
                            label: (b.getAttribute('aria-label') || '').slice(0, 45),
                            text: (b.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 25),
                            pressed: b.getAttribute('aria-pressed')
                        }))
                        .filter(x => x.label || x.text)
                        .slice(0, 15);
                }"""
            )
            logger.info("[LinkedIn Likes] Botões em Primary content após %ds: %s", max_wait_seconds, sample)
        except Exception:
            pass
        return "not_found"

    for _ in range(12):
        await asyncio.sleep(0.8)
        if await _is_post_liked(li_page):
            return "liked"

    return "not_found"


async def run_le_likes_cycle(
    context: Any,
    settings: Settings,
    storage: TaskStorage,
    max_per_hour: int = 10,
    notifier: TelegramNotifier | None = None,
    supabase: SupabaseSync | None = None,
    stop_event: asyncio.Event | None = None,
) -> tuple[str, int]:
    """Executa 1 tarefa em le-likes. Retorna (resultado, cooldown_extra_s)."""
    list_page = next(
        (p for p in context.pages if "taskpul.se/tasks/social/le-likes" in (p.url or "").lower()),
        context.pages[0] if context.pages else await context.new_page(),
    )
    await list_page.bring_to_front()
    logger.info("[LinkedIn Likes] Abrindo: %s", LE_LIKES_URL)
    await list_page.goto(LE_LIKES_URL, wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(random.uniform(1.8, 2.8))

    if not await _handle_captcha_if_present(list_page, notifier, supabase, stop_event=stop_event):
        return "skipped", 0

    await _cancel_and_hide_if_in_progress(list_page)

    cooldown = await _read_page_cooldown(list_page)
    if cooldown and cooldown > 0:
        wait_extra = cooldown + random.randint(2, 5)
        logger.info("[LinkedIn Likes] Cooldown detectado: %ds (aguardando %ds).", cooldown, wait_extra)
        return "cooldown", wait_extra

    candidates = await _extract_le_like_tasks(list_page)
    logger.info("[LinkedIn Likes] Posts encontrados: %d", len(candidates))

    if not candidates:
        await list_page.reload(wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(2.0)
        candidates = await _extract_le_like_tasks(list_page)
        if not candidates:
            return "empty", 0

    task, start_btn = candidates[0]

    allowed, reason = storage.can_run_more(
        max_per_hour=max_per_hour,
        max_per_day=settings.max_tasks_per_day,
        category_prefix="social:le_likes",
    )
    if not allowed:
        logger.info("[LinkedIn Likes] Pausa por cota: %s", reason)
        if notifier:
            await notifier.send(f"[BotPulse Social] {reason}")
        return "quota", 0

    if settings.dry_run:
        logger.info("[LinkedIn Likes][DRY-RUN] Simulando curtir '%s' ($%.4f | %s)", task.title, task.reward_usd, task.post_url)
        storage.record_task("social:le_likes", "dry_run", task.reward_usd, details=task.post_url)
        return "dry_run", 0

    li_page = None
    try:
        logger.info("[LinkedIn Likes] Iniciando '%s' ($%.4f)...", task.title, task.reward_usd)
        async with context.expect_page(timeout=15000) as new_page_info:
            await start_btn.click(timeout=10000)

        li_page = await new_page_info.value
        await li_page.wait_for_load_state("domcontentloaded", timeout=35000)
        await li_page.bring_to_front()
        logger.info("[LinkedIn Likes] Aguardando post do LinkedIn carregar (até 35s)...")
        await asyncio.sleep(random.uniform(3.0, 5.0))

        result = await _like_and_confirm(li_page)
        if result == "not_found":
            logger.warning("[LinkedIn Likes] Botão Like não encontrado/confirmado em '%s'. Fechando e ocultando.", task.title)
            await li_page.close()
            await list_page.bring_to_front()
            await _cancel_and_hide_if_in_progress(list_page)
            storage.record_task("social:le_likes", "skipped", 0.0, details="Botão Like ausente")
            return "skipped", 0

        hold = round(random.uniform(4.5, 6.2), 1)
        status_label = "já curtido" if result == "already" else "curtido"
        logger.info("[LinkedIn Likes] Post %s (azul)! Aguardando %.1fs e fechando aba...", status_label, hold)
        await asyncio.sleep(hold)

        await li_page.close()
        await list_page.bring_to_front()
        await asyncio.sleep(2.0)

        if await _cancel_and_hide_if_in_progress(list_page):
            logger.info("[LinkedIn Likes] Extensão não confirmou '%s'; cancelada e ocultada.", task.title)
            storage.record_task("social:le_likes", "skipped", 0.0, details="Cancel and Hide após curtir")
            return "skipped", 0

        storage.record_task(
            category="social:le_likes",
            status="completed",
            reward_usd=task.reward_usd,
            details=f"{task.post_url} ({status_label})",
        )
        if supabase:
            await supabase.log_task(
                category="social:le_likes",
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
                        "💼 Tarefa Social concluída (LinkedIn Curtidas)",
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
        logger.warning("[LinkedIn Likes] Erro na tarefa '%s': %s", task.title, exc)
        if li_page:
            try:
                await li_page.close()
            except Exception:
                pass
        await list_page.bring_to_front()
        await _cancel_and_hide_if_in_progress(list_page)
        storage.record_task("social:le_likes", "failed", 0.0, details=str(exc))
        return "skipped", 0
