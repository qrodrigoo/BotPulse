"""Módulo 'Instagram - Seguidores' (https://taskpul.se/tasks/social/ig-followers).

Fluxo:
1. Abre https://taskpul.se/tasks/social/ig-followers no Chromium real (com extensão ativa).
2. Verifica se há banner de cooldown ('You can start the next task in: Xs') e informa/aguarda.
3. Clica em 'Start' em um perfil elegível.
4. Na aba do Instagram, clica em 'Follow' / 'Seguir'.
5. Confirma que mudou para 'Following' / 'Requested' / 'Seguindo' / 'Solicitado'.
6. Aguarda 2–3.5s após confirmar e fecha a aba para a extensão registrar.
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
from taskpulse.notifier import TelegramNotifier
from taskpulse.storage import TaskStorage
from taskpulse.supabase_sync import SupabaseSync

logger = logging.getLogger(__name__)

IG_FOLLOWERS_URL = "https://taskpul.se/tasks/social/ig-followers"
_COOLDOWN_RE = re.compile(
    r"start the next task in:\s*(?:(\d+)\s*m\s*)?(?:(\d+)\s*s)?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class IgFollowerTask:
    """Representa uma linha da tabela de seguidores do Instagram."""

    title: str
    profile_url: str
    reward_usd: float


def parse_cooldown_seconds(text: str) -> int | None:
    """Extrai o tempo de cooldown (ex.: '10s', '1m 20s', '2m') do aviso de pausa."""
    match = _COOLDOWN_RE.search(text)
    if not match:
        return None
    mins = int(match.group(1)) if match.group(1) else 0
    secs = int(match.group(2)) if match.group(2) else 0
    total = mins * 60 + secs
    return total if total > 0 else None


async def _read_page_cooldown(page: Any) -> int | None:
    try:
        body_text = await page.locator("body").inner_text()
        return parse_cooldown_seconds(body_text)
    except Exception:
        return None


async def _extract_ig_follower_tasks(page: Any) -> list[tuple[IgFollowerTask, Any]]:
    rows = page.locator("table tbody tr")
    count = await rows.count()
    found: list[tuple[IgFollowerTask, Any]] = []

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

        reward = parse_reward_usd(row_text) or 0.0026
        lines = [ln.strip() for ln in row_text.splitlines() if ln.strip()]
        title = lines[0] if lines else f"IG Follow #{idx}"
        profile_url = next((ln for ln in lines if "instagram.com/" in ln.lower()), "")
        found.append((IgFollowerTask(title=title, profile_url=profile_url, reward_usd=reward), start_btn))

    return found


async def _is_already_following(ig_page: Any) -> bool:
    """Verifica no cabeçalho do perfil se o botão já mostra Following/Requested/Seguindo."""
    try:
        return bool(
            await ig_page.evaluate(
                """() => {
                    const root = document.querySelector('header') || document.body;
                    const els = Array.from(root.querySelectorAll('button, [role="button"], span, div'));
                    return els.some(el => {
                        const r = el.getBoundingClientRect();
                        if (r.width === 0 || r.height === 0) return false;
                        const t = (el.innerText || '').trim().toLowerCase();
                        if (t.length > 20 || /\\d/.test(t)) return false;
                        return ['following', 'requested', 'seguindo', 'solicitado'].includes(t);
                    });
                }"""
            )
        )
    except Exception:
        return False


async def _debug_header_buttons(ig_page: Any) -> list[str]:
    try:
        return await ig_page.evaluate(
            """() => {
                const root = document.querySelector('header') || document.body;
                return Array.from(root.querySelectorAll('button, [role="button"]'))
                    .map(el => (el.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 25))
                    .filter(Boolean)
                    .slice(0, 10);
            }"""
        )
    except Exception:
        return []


async def _follow_and_confirm(ig_page: Any) -> str:
    """Tenta seguir o perfil. Retorna 'followed', 'already', ou 'not_found'."""
    if await _is_already_following(ig_page):
        return "already"

    follow_btn = ig_page.locator("header button, header [role='button'], button, [role='button']").filter(
        has_text=re.compile(r"^\s*(Follow|Seguir|Follow Back|Seguir de volta)\s*$", re.IGNORECASE)
    ).first
    try:
        await follow_btn.wait_for(state="visible", timeout=8000)
        await follow_btn.click(timeout=5000)
    except Exception:
        logger.info("[IG Followers] Botões no header: %s", await _debug_header_buttons(ig_page))
        return "not_found"

    # Aguarda confirmação visual de 'Following' / 'Requested' / 'Seguindo'
    for _ in range(12):
        await asyncio.sleep(0.8)
        if await _is_already_following(ig_page):
            return "followed"

    # Se não achou 'Following' após clicar, loga os botões reais para diagnóstico
    logger.info("[IG Followers] Após clique, botões no header: %s", await _debug_header_buttons(ig_page))
    try:
        if await follow_btn.count() == 0 or not await follow_btn.is_visible():
            return "followed"
    except Exception:
        return "followed"

    return "not_found"


async def run_ig_followers_cycle(
    context: Any,
    settings: Settings,
    storage: TaskStorage,
    max_per_hour: int = 10,
    notifier: TelegramNotifier | None = None,
    supabase: SupabaseSync | None = None,
    stop_event: asyncio.Event | None = None,
) -> tuple[str, int]:
    """Executa 1 tarefa em ig-followers.

    Retorna (resultado, cooldown_extra_s):
    - 'completed': tarefa concluída
    - 'skipped': tarefa pulada/ocultada
    - 'empty': sem tarefas disponíveis
    - 'cooldown': categoria em cooldown (com segundos restantes)
    - 'quota': limite horário/diário atingido
    - 'dry_run': simulação
    """
    list_page = next(
        (p for p in context.pages if "taskpul.se/tasks/social/ig-followers" in (p.url or "").lower()),
        context.pages[0] if context.pages else await context.new_page(),
    )
    await list_page.bring_to_front()
    logger.info("[IG Followers] Abrindo: %s", IG_FOLLOWERS_URL)
    await list_page.goto(IG_FOLLOWERS_URL, wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(random.uniform(1.8, 2.8))

    if not await _handle_captcha_if_present(list_page, notifier, supabase, stop_event=stop_event):
        return "skipped", 0

    await _cancel_and_hide_if_in_progress(list_page)

    cooldown = await _read_page_cooldown(list_page)
    if cooldown and cooldown > 0:
        wait_extra = cooldown + random.randint(2, 5)
        logger.info("[IG Followers] Cooldown detectado: %ds (aguardando %ds).", cooldown, wait_extra)
        return "cooldown", wait_extra

    candidates = await _extract_ig_follower_tasks(list_page)
    logger.info("[IG Followers] Perfis encontrados: %d", len(candidates))

    if not candidates:
        await list_page.reload(wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(2.0)
        candidates = await _extract_ig_follower_tasks(list_page)
        if not candidates:
            return "empty", 0

    task, start_btn = candidates[0]

    allowed, reason = storage.can_run_more(
        max_per_hour=max_per_hour,
        max_per_day=settings.max_tasks_per_day,
        category_prefix="social:ig_followers",
    )
    if not allowed:
        logger.info("[IG Followers] Pausa por cota: %s", reason)
        if notifier:
            await notifier.send(f"[BotPulse Social] {reason}")
        return "quota", 0

    if settings.dry_run:
        logger.info("[IG Followers][DRY-RUN] Simulando seguir '%s' ($%.4f | %s)", task.title, task.reward_usd, task.profile_url)
        storage.record_task("social:ig_followers", "dry_run", task.reward_usd, details=task.profile_url)
        return "dry_run", 0

    ig_page = None
    try:
        logger.info("[IG Followers] Iniciando '%s' ($%.4f)...", task.title, task.reward_usd)
        async with context.expect_page(timeout=15000) as new_page_info:
            await start_btn.click(timeout=10000)

        ig_page = await new_page_info.value
        await ig_page.wait_for_load_state("domcontentloaded", timeout=25000)
        await ig_page.bring_to_front()
        await asyncio.sleep(random.uniform(2.5, 4.0))

        result = await _follow_and_confirm(ig_page)
        if result == "not_found":
            logger.warning("[IG Followers] Botão Follow/Seguir não encontrado em '%s'. Fechando e ocultando.", task.title)
            await ig_page.close()
            await list_page.bring_to_front()
            await _cancel_and_hide_if_in_progress(list_page)
            storage.record_task("social:ig_followers", "skipped", 0.0, details="Botão Follow ausente")
            return "skipped", 0

        # Espera 2 a 3.5s depois que 'Following/Seguindo' apareceu na página e fecha
        hold = round(random.uniform(2.2, 3.5), 1)
        status_label = "já seguia" if result == "already" else "seguido"
        logger.info("[IG Followers] Perfil %s! Aguardando %.1fs e fechando aba...", status_label, hold)
        await asyncio.sleep(hold)

        await ig_page.close()
        await list_page.bring_to_front()
        await asyncio.sleep(2.0)

        if await _cancel_and_hide_if_in_progress(list_page):
            logger.info("[IG Followers] Extensão não confirmou '%s'; tarefa cancelada e ocultada.", task.title)
            storage.record_task("social:ig_followers", "skipped", 0.0, details="Cancel and Hide após seguir")
            return "skipped", 0

        storage.record_task(
            category="social:ig_followers",
            status="completed",
            reward_usd=task.reward_usd,
            details=f"{task.profile_url} ({status_label})",
        )
        if supabase:
            await supabase.log_task(
                category="social:ig_followers",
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
                        "👤 Tarefa Social concluída (IG Seguidores)",
                        f"📌 {task.title} ({status_label})",
                        f"💵 Valor: ${task.reward_usd:.4f}",
                        f"📊 Hoje: {summary['today_count']} tarefas | ${summary['today_usd']:.4f}",
                        f"🏆 Total geral: {summary['total_count']} tarefas | ${summary['total_usd']:.4f}",
                    ]
                )
            )
        # Pausa extra se a página já entrar em cooldown após seguir
        await asyncio.sleep(1.5)
        post_cd = await _read_page_cooldown(list_page)
        return "completed", (post_cd + random.randint(2, 5)) if post_cd else 0

    except BotStoppedByUser:
        raise
    except Exception as exc:
        logger.warning("[IG Followers] Erro na tarefa '%s': %s", task.title, exc)
        if ig_page:
            try:
                await ig_page.close()
            except Exception:
                pass
        await list_page.bring_to_front()
        await _cancel_and_hide_if_in_progress(list_page)
        storage.record_task("social:ig_followers", "failed", 0.0, details=str(exc))
        return "skipped", 0
