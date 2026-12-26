"""Módulo 'Instagram - Comentários' (https://taskpul.se/tasks/social/ig-comments).

Fluxo:
1. Abre https://taskpul.se/tasks/social/ig-comments no Chromium real (com a extensão TaskPulse ativa).
2. Clica em 'Start' em uma tarefa elegível.
3. Lê o texto exato do comentário no modal 'Copy the comment text before publishing' (textarea).
4. Clica em 'Copy and Publish' e captura a nova aba do Instagram (/p/ ou /reels/).
5. Se for Reel, clica no ícone de comentários para abrir 'Add a comment...'.
6. Se comentários estiverem desativados/indisponíveis, fecha a aba e pula com segurança.
7. Cola o comentário, publica (Enter ou botão Post), confirma que apareceu no post,
   aguarda alguns segundos humanos e fecha a aba para a extensão confirmar.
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
from taskpulse.notifier import TelegramNotifier
from taskpulse.storage import TaskStorage
from taskpulse.supabase_sync import SupabaseSync

logger = logging.getLogger(__name__)

IG_COMMENTS_URL = "https://taskpul.se/tasks/social/ig-comments"


@dataclass(frozen=True)
class IgCommentTask:
    """Representa uma linha da tabela de comentários do Instagram."""

    title: str
    post_url: str
    reward_usd: float


async def _extract_ig_comment_tasks(page: Any) -> list[tuple[IgCommentTask, Any]]:
    """Extrai linhas com botão Start/Iniciar da página ig-comments."""
    rows = page.locator("table tbody tr")
    count = await rows.count()
    found: list[tuple[IgCommentTask, Any]] = []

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

        reward = parse_reward_usd(row_text) or 0.0028
        lines = [ln.strip() for ln in row_text.splitlines() if ln.strip()]
        title = lines[0] if lines else f"IG Comment #{idx}"
        post_url = next((ln for ln in lines if "instagram.com/" in ln.lower()), "")

        found.append((IgCommentTask(title=title, post_url=post_url, reward_usd=reward), start_btn))

    return found


async def _read_comment_modal(page: Any) -> tuple[str | None, Any | None]:
    """Lê o texto do <textarea> no modal 'Copy the comment text before publishing'."""
    textarea = page.locator("textarea").first
    try:
        await textarea.wait_for(state="visible", timeout=8000)
        comment_text = (await textarea.input_value()).strip()
    except Exception:
        return None, None

    publish_btn = page.locator("button, a").filter(
        has_text=re.compile(r"Copy and Publish|Copiar e Publicar", re.IGNORECASE)
    ).first
    if await publish_btn.count() == 0:
        return None, None

    return comment_text, publish_btn


async def _cancel_modal_if_open(page: Any) -> None:
    try:
        cancel_btn = page.locator("button").filter(
            has_text=re.compile(r"^\s*(Cancel|Cancelar)\s*$", re.IGNORECASE)
        ).first
        if await cancel_btn.count() > 0 and await cancel_btn.is_visible():
            await cancel_btn.click(timeout=3000)
    except Exception:
        pass


async def _cancel_and_hide_if_in_progress(page: Any) -> bool:
    """Se houver banner 'Task in progress...', clica em 'Cancel and Hide' para liberar."""
    try:
        btn = page.locator("button, a").filter(
            has_text=re.compile(r"Cancel and Hide|Cancelar e Ocultar", re.IGNORECASE)
        ).first
        if await btn.count() > 0 and await btn.is_visible():
            await btn.click(timeout=4000)
            logger.info("[Social] Botão 'Cancel and Hide' clicado para liberar e ocultar tarefa.")
            await asyncio.sleep(1.5)
            return True
    except Exception:
        pass
    return False


async def _open_comment_box_if_needed(ig_page: Any) -> Any | None:
    """Encontra o campo de comentário no Instagram (post /p/ ou reel /reels/)."""
    # Se já estiver visível, retorna direto
    input_sel = (
        "textarea[placeholder*='comment' i], "
        "textarea[placeholder*='coment' i], "
        "textarea[aria-label*='comment' i], "
        "textarea[aria-label*='coment' i], "
        "input[placeholder*='comment' i], "
        "input[placeholder*='coment' i]"
    )
    box = ig_page.locator(input_sel).first
    if await box.count() > 0 and await box.is_visible():
        return box

    # Em Reels (/reels/...), precisa clicar no ícone de balão (Comment / Comentar) primeiro
    for icon_sel in (
        "svg[aria-label='Comment']",
        "svg[aria-label='Comentar']",
        "button[aria-label*='Comment' i]",
        "button[aria-label*='Comentar' i]",
        "[role='button']:has(svg[aria-label='Comment'])",
        "[role='button']:has(svg[aria-label='Comentar'])",
    ):
        icon = ig_page.locator(icon_sel).first
        try:
            if await icon.count() > 0 and await icon.is_visible():
                await icon.click(timeout=4000)
                await asyncio.sleep(random.uniform(1.2, 2.0))
                break
        except Exception:
            continue

    box = ig_page.locator(input_sel).first
    try:
        await box.wait_for(state="visible", timeout=5000)
        return box
    except Exception:
        return None


async def _comments_disabled(ig_page: Any) -> bool:
    try:
        txt = (await ig_page.locator("body").inner_text()).lower()
        return any(
            token in txt
            for token in (
                "comments on this post have been limited",
                "comments are turned off",
                "os comentários nesta publicação foram limitados",
                "os comentários estão desativados",
                "couldn't load post",
                "page isn't available",
                "página não está disponível",
            )
        )
    except Exception:
        return False


_COMMENT_INPUT_SEL = (
    "textarea[placeholder*='comment' i], "
    "textarea[placeholder*='coment' i], "
    "textarea[aria-label*='comment' i], "
    "textarea[aria-label*='coment' i], "
    "input[placeholder*='comment' i], "
    "input[placeholder*='coment' i]"
)


async def _publish_and_verify_comment(ig_page: Any, box: Any, comment_text: str) -> bool:
    """Preenche o comentário (re-buscando se o React recriar o input), publica e confirma."""
    del box  # Sempre re-consulta o seletor atual para evitar nó stale após re-render do React
    current_box = ig_page.locator(_COMMENT_INPUT_SEL).first
    try:
        await current_box.scroll_into_view_if_needed(timeout=6000)
        await current_box.click(timeout=10000, force=True)
    except Exception:
        await current_box.focus(timeout=6000)

    await asyncio.sleep(random.uniform(0.4, 0.8))

    # Re-busca novamente após o clique porque o Instagram às vezes troca <input> por <textarea>
    active_box = ig_page.locator(_COMMENT_INPUT_SEL).first
    try:
        await active_box.fill(comment_text, timeout=10000)
    except Exception:
        await ig_page.keyboard.insert_text(comment_text)

    await asyncio.sleep(random.uniform(0.6, 1.3))

    # Tenta clicar no botão Post/Publicar; se não achar, usa Enter
    post_btn = ig_page.locator("div[role='button'], button").filter(
        has_text=re.compile(r"^\s*(Post|Publicar)\s*$", re.IGNORECASE)
    ).first
    try:
        if await post_btn.count() > 0 and await post_btn.is_visible():
            await post_btn.click(timeout=5000)
        else:
            await ig_page.keyboard.press("Enter")
    except Exception:
        await ig_page.keyboard.press("Enter")

    # Aguarda um instante para o Instagram processar e confirmar o comentário no DOM
    snippet = comment_text[:20].strip()
    for _ in range(8):
        await asyncio.sleep(1.5)
        try:
            body_text = await ig_page.locator("body").inner_text()
            current_val = ""
            try:
                check_box = ig_page.locator(_COMMENT_INPUT_SEL).first
                if await check_box.count() > 0:
                    current_val = (await check_box.input_value()).strip()
            except Exception:
                pass
            if (not current_val) and snippet and snippet in body_text:
                return True
        except Exception:
            continue

    return False


_COOLDOWN_RE = re.compile(
    r"start the next task in:\s*(?:(\d+)\s*m\s*)?(?:(\d+)\s*s)?",
    re.IGNORECASE,
)


async def _read_comment_cooldown(page: Any) -> int | None:
    try:
        body_text = await page.locator("body").inner_text()
        match = _COOLDOWN_RE.search(body_text)
        if not match:
            return None
        mins = int(match.group(1)) if match.group(1) else 0
        secs = int(match.group(2)) if match.group(2) else 0
        total = mins * 60 + secs
        return total if total > 0 else None
    except Exception:
        return None


async def run_ig_comments_cycle(
    context: Any,
    settings: Settings,
    storage: TaskStorage,
    max_per_hour: int = 10,
    notifier: TelegramNotifier | None = None,
    supabase: SupabaseSync | None = None,
    stop_event: asyncio.Event | None = None,
) -> tuple[str, int]:
    """Executa 1 tarefa em https://taskpul.se/tasks/social/ig-comments.

    Retorna: (status, cooldown_extra_s)
    status: 'completed', 'skipped', 'empty', 'cooldown', 'quota' ou 'dry_run'.
    """
    list_page = next(
        (p for p in context.pages if "taskpul.se/tasks/social/ig-comments" in (p.url or "").lower()),
        context.pages[0] if context.pages else await context.new_page(),
    )
    await list_page.bring_to_front()
    logger.info("[IG Comments] Abrindo: %s", IG_COMMENTS_URL)
    await list_page.goto(IG_COMMENTS_URL, wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(random.uniform(2.0, 3.0))

    if not await _handle_captcha_if_present(list_page, notifier, supabase, stop_event=stop_event):
        return "skipped", 0

    # Libera qualquer tarefa anterior que tenha ficado presa como "Task in progress..."
    await _cancel_and_hide_if_in_progress(list_page)

    cooldown = await _read_comment_cooldown(list_page)
    if cooldown and cooldown > 0:
        wait_extra = cooldown + random.randint(2, 5)
        logger.info("[IG Comments] Cooldown detectado: %ds (aguardando %ds).", cooldown, wait_extra)
        return "cooldown", wait_extra

    candidates = await _extract_ig_comment_tasks(list_page)
    logger.info("[IG Comments] Tarefas encontradas: %d", len(candidates))

    if not candidates:
        logger.info("[IG Comments] Nenhuma tarefa encontrada. Atualizando (F5)...")
        await list_page.reload(wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(2.5)
        candidates = await _extract_ig_comment_tasks(list_page)
        logger.info("[IG Comments] Após F5: %d tarefa(s).", len(candidates))
        if not candidates:
            return "empty", 0

    # Pega 1 tarefa por ciclo para respeitar ritmo humano e evitar linhas obsoletas
    task, start_btn = candidates[0]

    allowed, reason = storage.can_run_more(
        max_per_hour=max_per_hour,
        max_per_day=settings.max_tasks_per_day,
        category_prefix="social:ig_comments",
    )
    if not allowed:
        logger.info("[IG Comments] Pausa por cota: %s", reason)
        if notifier:
            await notifier.send(f"[BotPulse Social] {reason}")
        return "quota", 0

    if settings.dry_run:
        logger.info("[IG Comments][DRY-RUN] Simulando clique em '%s' ($%.4f | %s)", task.title, task.reward_usd, task.post_url)
        storage.record_task("social:ig_comments", "dry_run", task.reward_usd, details=task.post_url)
        return "dry_run", 0

    ig_page = None
    try:
        logger.info("[IG Comments] Iniciando '%s' ($%.4f)...", task.title, task.reward_usd)
        await start_btn.click(timeout=10000)

        comment_text, publish_btn = await _read_comment_modal(list_page)
        if not comment_text or publish_btn is None:
            logger.warning("[IG Comments] Modal de comentário não abriu ou estava vazio.")
            await _cancel_modal_if_open(list_page)
            return "skipped", 0

        logger.info("[IG Comments] Texto capturado: %r", comment_text)

        async with context.expect_page(timeout=15000) as new_page_info:
            await publish_btn.click(timeout=8000)

        ig_page = await new_page_info.value
        await ig_page.wait_for_load_state("domcontentloaded", timeout=25000)
        await ig_page.bring_to_front()
        await asyncio.sleep(random.uniform(3.0, 5.0))

        if await _comments_disabled(ig_page):
            logger.warning("[IG Comments] Comentários desativados/limitados em '%s'. Ocultando e pulando.", task.title)
            await ig_page.close()
            await list_page.bring_to_front()
            await _cancel_and_hide_if_in_progress(list_page)
            storage.record_task("social:ig_comments", "skipped", 0.0, details="Comentários desativados/limitados")
            return "skipped", 0

        box = await _open_comment_box_if_needed(ig_page)
        if box is None:
            logger.warning("[IG Comments] Campo de comentário não apareceu em '%s' (%s). Fechando e ocultando.", task.title, ig_page.url)
            await ig_page.close()
            await list_page.bring_to_front()
            await _cancel_and_hide_if_in_progress(list_page)
            storage.record_task("social:ig_comments", "skipped", 0.0, details="Campo de comentário ausente")
            return "skipped", 0

        ok = await _publish_and_verify_comment(ig_page, box, comment_text)
        if not ok:
            logger.warning("[IG Comments] Não consegui confirmar se o comentário foi publicado em '%s'. Fechando e ocultando.", task.title)
            await ig_page.close()
            await list_page.bring_to_front()
            await _cancel_and_hide_if_in_progress(list_page)
            storage.record_task("social:ig_comments", "failed", 0.0, details="Não confirmado no DOM")
            return "skipped", 0

        extra_wait = round(random.uniform(4.0, 8.0), 1)
        logger.info("[IG Comments] Comentário confirmado! Aguardando %.1fs para a extensão registrar...", extra_wait)
        await asyncio.sleep(extra_wait)

        await ig_page.close()
        await list_page.bring_to_front()
        await asyncio.sleep(2.0)

        if await _cancel_and_hide_if_in_progress(list_page):
            logger.info("[IG Comments] Extensão não confirmou '%s'; tarefa cancelada e ocultada.", task.title)
            storage.record_task("social:ig_comments", "skipped", 0.0, details="Cancel and Hide após comentar")
            return "skipped", 0

        storage.record_task(
            category="social:ig_comments",
            status="completed",
            reward_usd=task.reward_usd,
            details=f"{task.post_url} | {comment_text[:60]}",
        )
        if supabase:
            await supabase.log_task(
                category="social:ig_comments",
                status="completed",
                reward_usd=task.reward_usd,
                title=task.title,
                details=comment_text[:80],
            )
        if notifier:
            summary = storage.get_summary()
            await notifier.send(
                "\n".join(
                    [
                        "💬 Tarefa Social concluída (IG Comentários)",
                        f"📌 {task.title}",
                        f"📝 Comentário: {comment_text}",
                        f"💵 Valor: ${task.reward_usd:.4f}",
                        f"📊 Hoje: {summary['today_count']} tarefas | ${summary['today_usd']:.4f}",
                        f"🏆 Total geral: {summary['total_count']} tarefas | ${summary['total_usd']:.4f}",
                    ]
                )
            )
        await asyncio.sleep(1.5)
        post_cd = await _read_comment_cooldown(list_page)
        return "completed", (post_cd + random.randint(2, 5)) if post_cd else 0

    except BotStoppedByUser:
        raise
    except Exception as exc:
        logger.warning("[IG Comments] Erro na tarefa '%s': %s", task.title, exc)
        if ig_page:
            try:
                await ig_page.close()
            except Exception:
                pass
        await list_page.bring_to_front()
        await _cancel_and_hide_if_in_progress(list_page)
        storage.record_task("social:ig_comments", "failed", 0.0, details=str(exc))
        return "skipped", 0
