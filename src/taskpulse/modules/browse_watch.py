"""Módulo 'Navegue e assista' (https://taskpul.se/tasks/surfing/) via DOM real (CDP).

Lida com:
- Navegação: abre o TaskPulse Viewer, fecha popups extras e aguarda tempo + margem humana.
- Visualizações (YouTube): clica no play dentro do iframe do YouTube para iniciar o contador.
- CAPTCHA interativo: alerta no Telegram, espera 15s e pergunta Vou resolver / Não vou resolver.
"""

import asyncio
from dataclasses import dataclass
import logging
import random
import re
from typing import Any, Literal

from taskpulse.config import Settings
from taskpulse.notifier import TelegramNotifier
from taskpulse.storage import TaskStorage
from taskpulse.supabase_sync import SupabaseSync

logger = logging.getLogger(__name__)

TaskKind = Literal["navigation", "youtube"]

_DURATION_RE = re.compile(r"(\d+)\s*(?:seg|s|sec)", re.IGNORECASE)
_REWARD_RE = re.compile(r"\$?\s*(0[.,]\d{3,5})")
_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
_CAPTCHA_TOKENS = (
    "captcha",
    "verify you are human",
    "verify you're human",
    "complete the captcha",
    "human verification",
    "solve the captcha",
    "verificação humana",
    "não sou um robô",
    "i'm not a robot",
    "cloudflare",
    "selecione todas as imagens",
)


class BotStoppedByUser(Exception):
    """Sinaliza parada total solicitada pelo usuário (App ou Telegram)."""


@dataclass(frozen=True)
class SurfingTask:
    """Representa uma tarefa listada na página de surfing."""

    task_id: str
    title: str
    kind: TaskKind
    duration_seconds: int
    reward_usd: float


def parse_duration_seconds(text: str) -> int | None:
    """Extrai duração em segundos de textos como '30seg' ou '15 seg'."""
    match = _DURATION_RE.search(text)
    return int(match.group(1)) if match else None


def parse_reward_usd(text: str) -> float | None:
    """Extrai valor em USD de textos como '$0.0014'."""
    match = _REWARD_RE.search(text)
    if not match:
        return None
    return float(match.group(1).replace(",", "."))


def compute_human_wait_seconds(
    base_duration: int,
    extra_min: float,
    extra_max: float,
) -> tuple[float, float]:
    """Calcula tempo total com margem aleatória humana acima do pedido."""
    low = max(0.5, min(extra_min, extra_max))
    high = max(low, extra_max)
    extra = round(random.uniform(low, high), 1)
    total = round(base_duration + extra, 1)
    return extra, total


def _detect_kind(row_text: str) -> TaskKind:
    lowered = row_text.lower()
    if any(tok in lowered for tok in ("visualiza", "youtube", "views", "video", "vídeo", "watch")):
        return "youtube"
    return "navigation"


async def _is_login_required(page: Any) -> bool:
    url = (page.url or "").lower()
    if any(token in url for token in ("login", "signin", "auth", "entrar")):
        return True
    if "/tasks/surfing" not in url:
        return True
    try:
        if await page.locator("input[type='password']").count() > 0:
            return True
    except Exception:
        pass
    return False


def _is_authenticated_url(url: str) -> bool:
    lowered = url.lower()
    return any(path in lowered for path in ("/dashboard", "/earning_hub", "/tasks/"))


async def _ensure_logged_in(
    page: Any,
    settings: Settings,
    notifier: TelegramNotifier | None = None,
    stop_event: asyncio.Event | None = None,
    wait_timeout_seconds: int = 300,
) -> bool:
    """Verifica se está logado; se precisar, mantém a janela aberta aguardando login."""
    if not await _is_login_required(page):
        return True

    if settings.headless:
        msg = "Sessão não autenticada (HEADLESS=true). Abra o navegador com tela para logar."
        logger.warning(msg)
        if notifier:
            await notifier.send(f"🔐 [BotPulse] {msg}")
        return False

    logger.warning("Login necessário! Entre na sua conta na janela do navegador aberta...")
    if notifier:
        await notifier.send("🔐 [BotPulse] Login necessário no navegador do centralrr. Entre na sua conta.")

    waited = 0
    while waited < wait_timeout_seconds:
        if stop_event and stop_event.is_set():
            return False
        await asyncio.sleep(3)
        waited += 3
        current_url = page.url or ""
        if _is_authenticated_url(current_url):
            logger.info("Login detectado (%s)! Indo para %s", current_url, settings.surfing_url)
            await page.goto(settings.surfing_url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(2)
            return not await _is_login_required(page)

    return False


async def _page_has_captcha(page: Any) -> bool:
    """Verifica CAPTCHA na página atual (apenas elementos visíveis no TaskPulse)."""
    try:
        title = (await page.title() or "").lower()
        if any(token in title for token in ("just a moment", "attention required", "cloudflare")):
            return True
        body_text = (await page.locator("body").inner_text()).lower()
        if any(token in body_text for token in _CAPTCHA_TOKENS):
            return True
        iframes = page.locator(
            "iframe[src*='recaptcha']:visible, iframe[src*='hcaptcha']:visible, iframe[src*='turnstile']:visible"
        )
        if await iframes.count() > 0:
            return True
    except Exception:
        return False
    return False


_TITLE_TIMER_RE = re.compile(r"\[(\d+)\]")
_BADGE_TIMER_RE = re.compile(r"\b(\d+)\s*s\b", re.IGNORECASE)


async def _read_viewer_remaining_seconds(viewer_page: Any) -> int | None:
    """Lê os segundos restantes direto do título '[28] TaskPulse Viewer' ou do topo."""
    try:
        title = await viewer_page.title() or ""
        m = _TITLE_TIMER_RE.search(title)
        if m:
            return int(m.group(1))
    except Exception:
        pass

    try:
        # Procura o contador numérico curto no cabeçalho superior da página do Viewer
        header_text = await viewer_page.evaluate(
            """() => {
                const topEls = Array.from(document.querySelectorAll('div, span, button, p'))
                    .filter(el => {
                        const r = el.getBoundingClientRect();
                        return r.top >= 0 && r.top < 90 && r.width > 0 && r.width < 160;
                    })
                    .map(el => (el.innerText || '').trim())
                    .filter(t => /^\\d+\\s*s$/i.test(t));
                return topEls[0] || '';
            }"""
        )
        if header_text:
            m2 = _BADGE_TIMER_RE.search(header_text)
            if m2:
                return int(m2.group(1))
    except Exception:
        pass

    return None


async def _handle_captcha_if_present(
    page: Any,
    notifier: TelegramNotifier | None,
    supabase: SupabaseSync | None,
    stop_event: asyncio.Event | None = None,
) -> bool:
    """Detecta CAPTCHA, aguarda 15s e conduz decisão interativa no Telegram."""
    if not await _page_has_captcha(page):
        return True

    logger.warning("CAPTCHA detectado! Monitorando até 25s para ver se some sozinho...")
    if notifier:
        await notifier.send("⚠️ CAPTCHA detectado! Verificando se ele some sozinho...")

    # Checa a cada 2s durante 25s para retomar IMEDIATAMENTE se sumir antes
    for _ in range(12):
        if stop_event and stop_event.is_set():
            raise BotStoppedByUser()
        await asyncio.sleep(2)
        if not await _page_has_captcha(page):
            logger.info("CAPTCHA sumiu sozinho! Continuando imediatamente.")
            if notifier:
                await notifier.send("✅ CAPTCHA sumiu sozinho! Continuando normalmente.")
            return True

    if not notifier or not notifier.enabled:
        logger.warning(
            "CAPTCHA ainda ativo e Telegram não está configurado no .env! "
            "Mantendo a aba aberta até você resolver manualmente..."
        )
        while True:
            if stop_event and stop_event.is_set():
                raise BotStoppedByUser()
            await asyncio.sleep(3)
            if not await _page_has_captcha(page):
                logger.info("CAPTCHA resolvido manualmente! Continuando.")
                return True

    async def _is_cleared() -> bool:
        if stop_event and stop_event.is_set():
            raise BotStoppedByUser()
        return not await _page_has_captcha(page)

    decision = await notifier.ask_captcha_decision(check_cleared=_is_cleared)
    if decision == "cleared":
        logger.info("CAPTCHA sumiu sozinho enquanto aguardava resposta! Continuando.")
        await notifier.send("✅ CAPTCHA sumiu sozinho! Pode deixar que eu já continuei.")
        return True
    if decision == "stop":
        await notifier.send("🛑 Bot parado conforme solicitado.")
        if supabase:
            await supabase.send_heartbeat("Parado pelo usuário (CAPTCHA)")
        raise BotStoppedByUser()

    await notifier.send("⏳ Ok! Aguardando você resolver o CAPTCHA no centralrr...")
    while True:
        if stop_event and stop_event.is_set():
            raise BotStoppedByUser()
        await asyncio.sleep(3)
        if not await _page_has_captcha(page):
            await notifier.send("✅ CAPTCHA resolvido! Retomando tarefas.")
            return True


async def _try_start_youtube_player(task_page: Any) -> None:
    """Clica no botão de play do YouTube dentro do iframe ou no centro do player."""
    await asyncio.sleep(random.uniform(1.5, 2.5))

    try:
        yt_frame = task_page.frame_locator("iframe[src*='youtube']").first
        play_btn = yt_frame.locator("button.ytp-large-play-button").first
        if await play_btn.count() > 0:
            await play_btn.click(timeout=4000)
            logger.info("Play clicado dentro do iframe do YouTube.")
            return
    except Exception:
        pass

    try:
        iframe_el = task_page.locator("iframe[src*='youtube']").first
        if await iframe_el.count() > 0:
            box = await iframe_el.bounding_box()
            if box:
                await task_page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                logger.info("Clique enviado no centro do player YouTube.")
                return
    except Exception:
        pass


async def _close_extra_popups(context: Any, list_page: Any, viewer_page: Any) -> None:
    """Fecha quaisquer abas extras (popups/anúncios) mantendo apenas lista e viewer."""
    for p in list(context.pages):
        if p is list_page or p is viewer_page:
            continue
        try:
            await p.close()
        except Exception:
            pass


async def _extract_tasks(page: Any) -> list[tuple[SurfingTask, Any]]:
    rows = page.locator("table tbody tr")
    count = await rows.count()
    found: list[tuple[SurfingTask, Any]] = []

    for idx in range(count):
        row = rows.nth(idx)
        row_text = await row.inner_text()
        kind = _detect_kind(row_text)
        duration = parse_duration_seconds(row_text)
        reward = parse_reward_usd(row_text)
        if kind is None or duration is None or reward is None:
            continue

        uuid_match = _UUID_RE.search(row_text)
        task_id = uuid_match.group(0) if uuid_match else f"row-{idx}"
        first_line = row_text.splitlines()[0].strip() if row_text.splitlines() else task_id
        start_btn = row.locator("a[href*='/tasks/surfing/']").first
        if await start_btn.count() == 0:
            start_btn = row.locator("button, a").filter(has_text=re.compile(r"Iniciar|Start", re.IGNORECASE)).first

        if await start_btn.count() == 0:
            continue

        if not uuid_match:
            href = (await start_btn.get_attribute("href")) or ""
            href_uuid = _UUID_RE.search(href)
            if href_uuid:
                task_id = href_uuid.group(0)

        found.append((
            SurfingTask(
                task_id=task_id,
                title=first_line,
                kind=kind,
                duration_seconds=duration,
                reward_usd=reward,
            ),
            start_btn,
        ))

    return found


def _is_task_eligible(task: SurfingTask, settings: Settings) -> bool:
    if task.reward_usd < settings.min_reward_usd:
        return False
    if task.kind == "navigation" and not settings.enable_navigation_tasks:
        return False
    if task.kind == "youtube" and not settings.enable_youtube_tasks:
        return False
    return True


async def run_browse_watch_cycle(
    context: Any,
    settings: Settings,
    storage: TaskStorage,
    notifier: TelegramNotifier | None = None,
    supabase: SupabaseSync | None = None,
    stop_event: asyncio.Event | None = None,
) -> int:
    """Executa um ciclo completo na página /tasks/surfing/ via DOM real."""
    list_page = next(
        (p for p in context.pages if "taskpul.se/tasks/surfing" in (p.url or "").lower()),
        context.pages[0] if context.pages else await context.new_page(),
    )
    await list_page.bring_to_front()
    logger.info("Abrindo lista de tarefas: %s", settings.surfing_url)
    await list_page.goto(settings.surfing_url, wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(random.uniform(1.5, 2.5))

    if not await _ensure_logged_in(list_page, settings, notifier=notifier, stop_event=stop_event):
        return 0

    if not await _handle_captcha_if_present(list_page, notifier, supabase, stop_event=stop_event):
        return 0

    candidates = await _extract_tasks(list_page)
    eligible = [(task, btn) for task, btn in candidates if _is_task_eligible(task, settings)]
    logger.info("Tarefas encontradas: %d | Elegíveis pelos filtros: %d", len(candidates), len(eligible))

    # Se não houver tarefas disponíveis, faz um reload explícito (F5) para confirmar se apareceram novas
    if not eligible and len(candidates) == 0:
        try:
            body_low = (await list_page.locator("body").inner_text()).lower()
        except Exception:
            body_low = ""
        if "no matching records" in body_low or "nenhum registro" in body_low or "nenhuma tarefa" in body_low:
            logger.info("Lista vazia ('No matching records found'). Atualizando página (F5) para conferir novas tarefas...")
            await list_page.reload(wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(random.uniform(2.0, 3.5))
            candidates = await _extract_tasks(list_page)
            eligible = [(task, btn) for task, btn in candidates if _is_task_eligible(task, settings)]
            logger.info("Após F5 — Tarefas encontradas: %d | Elegíveis: %d", len(candidates), len(eligible))

    if not eligible:
        if len(candidates) == 0:
            logger.info("Nenhuma tarefa disponível no momento. Próxima verificação no ciclo seguinte.")
        else:
            skipped = [(t.title[:30], t.kind, f"${t.reward_usd:.4f}") for t, _ in candidates]
            logger.info("Tarefas ignoradas pelos filtros (mín $%.4f): %s", settings.min_reward_usd, skipped)
        return 0

    processed = 0
    for task, start_btn in eligible:
        if stop_event and stop_event.is_set():
            break

        if supabase and not await supabase.is_device_enabled():
            logger.info("Execução pausada pelo painel remoto.")
            await supabase.send_heartbeat("Pausado pelo painel")
            break

        allowed, reason = storage.can_run_more(
            max_per_hour=settings.max_tasks_per_hour,
            max_per_day=settings.max_tasks_per_day,
            category_prefix="browse_watch:",
        )
        if not allowed:
            logger.info("Cota atingida: %s", reason)
            if notifier:
                await notifier.send(f"[BotPulse] {reason}")
            break

        extra, total_wait = compute_human_wait_seconds(
            task.duration_seconds,
            settings.extra_wait_min_seconds,
            settings.extra_wait_max_seconds,
        )

        if settings.dry_run:
            logger.info(
                "[DRY-RUN] %s (%s) | pedido=%ds + extra=%.1fs -> %.1fs | $%.4f",
                task.title,
                task.kind,
                task.duration_seconds,
                extra,
                total_wait,
                task.reward_usd,
            )
            storage.record_task(
                category=f"browse_watch:{task.kind}",
                status="dry_run",
                reward_usd=task.reward_usd,
                task_ref=task.task_id,
                details=f"Simulado {total_wait}s",
            )
            processed += 1
            continue

        logger.info(
            "Iniciando '%s' (%s) | pedido=%ds + extra=%.1fs = %.1fs | $%.4f",
            task.title,
            task.kind,
            task.duration_seconds,
            extra,
            total_wait,
            task.reward_usd,
        )
        viewer_page = None
        try:
            # Localiza pelo UUID único no href para não quebrar quando linhas anteriores somem da tabela
            target_btn = list_page.locator(f"a[href*='{task.task_id}']").first
            if await target_btn.count() == 0:
                target_btn = start_btn
                if await target_btn.count() == 0:
                    logger.info("Tarefa '%s' já não está mais na tabela; pulando.", task.title)
                    continue

            async with context.expect_page(timeout=15000) as new_page_info:
                await target_btn.click(timeout=10000)

            viewer_page = await new_page_info.value
            await viewer_page.wait_for_load_state("domcontentloaded", timeout=20000)
            await asyncio.sleep(1.5)

            # Se abrir popup extra, localiza o TaskPulse Viewer e fecha os intrusos
            for p in context.pages:
                if p is not list_page and "taskpul.se/tasks/surfing/" in (p.url or "").lower():
                    viewer_page = p
                    break
            await _close_extra_popups(context, list_page, viewer_page)
            await viewer_page.bring_to_front()

            if task.kind == "youtube":
                await _try_start_youtube_player(viewer_page)

            # Aguarda o CRONÔMETRO REAL do TaskPulse Viewer chegar a 0
            # (se o vídeo do YouTube parar para carregar, o timer também pausa e nós esperamos!)
            max_wait_seconds = task.duration_seconds + 90
            start_monotonic = asyncio.get_running_loop().time()
            last_timer_value: int | None = None
            last_timer_change = start_monotonic
            saw_real_timer = False
            timed_out = False

            while True:
                if stop_event and stop_event.is_set():
                    break

                now = asyncio.get_running_loop().time()
                elapsed = now - start_monotonic
                if elapsed >= max_wait_seconds:
                    logger.warning(
                        "Tempo máximo de segurança atingido (%.0fs) em '%s'.",
                        max_wait_seconds,
                        task.title,
                    )
                    timed_out = True
                    break

                await _close_extra_popups(context, list_page, viewer_page)
                await viewer_page.bring_to_front()

                remaining = await _read_viewer_remaining_seconds(viewer_page)
                if remaining is not None:
                    saw_real_timer = True
                    if remaining != last_timer_value:
                        last_timer_value = remaining
                        last_timer_change = now
                        logger.info("Cronômetro real ('%s'): %ds restantes", task.title, remaining)
                    if remaining <= 0:
                        logger.info("Cronômetro real chegou a 0! Aplicando extra humano de %.1fs...", extra)
                        await asyncio.sleep(extra)
                        break

                    # Se o timer travar por > 25s no mesmo segundo, checa CAPTCHA no TaskPulse
                    if (now - last_timer_change) > 25:
                        if not await _handle_captcha_if_present(
                            viewer_page, notifier, supabase, stop_event=stop_event
                        ):
                            timed_out = True
                            break
                        last_timer_change = asyncio.get_running_loop().time()
                else:
                    # Se não detectou timer no título/topo, usa o tempo calculado completo
                    if not saw_real_timer and elapsed >= total_wait:
                        break
                    # Se já havia visto o timer e ele sumiu após vários segundos, verifica se concluiu
                    if saw_real_timer and last_timer_value is not None and last_timer_value <= 2:
                        logger.info("Cronômetro concluído! Aplicando extra humano de %.1fs...", extra)
                        await asyncio.sleep(extra)
                        break

                if task.kind == "navigation" and elapsed < task.duration_seconds - 2:
                    try:
                        await viewer_page.mouse.wheel(0, random.randint(120, 320))
                    except Exception:
                        pass

                await asyncio.sleep(random.uniform(2.0, 3.5))

            await _close_extra_popups(context, list_page, viewer_page)

            # MUITO IMPORTANTE: o TaskPulse pode exibir CAPTCHA exatamente ao zerar o cronômetro!
            # Verificamos ANTES de fechar a aba para nunca perder a recompensa.
            if not timed_out:
                if not await _handle_captcha_if_present(
                    viewer_page, notifier, supabase, stop_event=stop_event
                ):
                    timed_out = True

            await viewer_page.close()
            await list_page.bring_to_front()

            if timed_out:
                storage.record_task(
                    category=f"browse_watch:{task.kind}",
                    status="failed",
                    reward_usd=0.0,
                    task_ref=task.task_id,
                    details="Timer travado ou timeout de segurança",
                )
                continue

            storage.record_task(
                category=f"browse_watch:{task.kind}",
                status="completed",
                reward_usd=task.reward_usd,
                task_ref=task.task_id,
                details=f"Aguardado {total_wait}s (base {task.duration_seconds}s + {extra}s)",
            )
            if supabase:
                await supabase.log_task(
                    category=f"browse_watch:{task.kind}",
                    status="completed",
                    reward_usd=task.reward_usd,
                    task_ref=task.task_id,
                    title=task.title,
                    details=f"Aguardado {total_wait}s",
                )
            processed += 1

            if notifier:
                summary = storage.get_summary()
                kind_label = "YouTube" if task.kind == "youtube" else "Navegação"
                await notifier.send(
                    "\n".join(
                        [
                            f"✅ Tarefa concluída ({kind_label})",
                            f"📌 {task.title}",
                            f"⏱ Tempo: {total_wait}s (pedido {task.duration_seconds}s + {extra}s)",
                            f"💵 Valor da tarefa: ${task.reward_usd:.4f}",
                            f"📊 Hoje: {summary['today_count']} tarefas | ${summary['today_usd']:.4f}",
                            f"🏆 Total geral: {summary['total_count']} tarefas | ${summary['total_usd']:.4f}",
                        ]
                    )
                )

            pause = random.uniform(settings.min_delay_seconds, settings.max_delay_seconds)
            logger.info("Pausa humana de %.1fs antes da próxima tarefa...", pause)
            await asyncio.sleep(pause)

        except BotStoppedByUser:
            raise
        except Exception as exc:
            logger.warning("Falha na tarefa '%s': %s", task.title, exc)
            storage.record_task(
                category=f"browse_watch:{task.kind}",
                status="failed",
                reward_usd=0.0,
                task_ref=task.task_id,
                details=str(exc),
            )
            if notifier:
                await notifier.send(f"⚠️ Falha na tarefa '{task.title}': {exc}")
            if viewer_page:
                try:
                    await viewer_page.close()
                except Exception:
                    pass
            await list_page.bring_to_front()

    return processed
