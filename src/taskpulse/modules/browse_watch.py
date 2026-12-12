"""Módulo 'Navegue e assista' (https://taskpul.se/tasks/surfing/).

Lida com as duas subcategorias de aprovação instantânea:
- Navegação: abre o site, mantém a aba ativa pelo tempo pedido + margem aleatória.
- Visualizações (YouTube): abre a página/vídeo, inicia o player e aguarda o tempo + margem aleatória.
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
_REWARD_RE = re.compile(r"\$?\s*(\d+(?:[.,]\d+)?)")
_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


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
    """Calcula tempo total com margem aleatória humana acima do pedido.

    Retorna (extra_escolhido, total_segundos).
    """
    low = max(0.5, min(extra_min, extra_max))
    high = max(low, extra_max)
    extra = round(random.uniform(low, high), 1)
    total = round(base_duration + extra, 1)
    return extra, total


def _detect_kind(row_text: str) -> TaskKind | None:
    lowered = row_text.lower()
    if "visualiza" in lowered or "youtube" in lowered:
        return "youtube"
    if "navega" in lowered:
        return "navigation"
    return None


async def _is_login_required(page: Any) -> bool:
    """Detecta se a página atual exige login ou redirecionou para fora de /tasks/surfing."""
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
    wait_timeout_seconds: int = 300,
) -> bool:
    """Verifica se está logado; se precisar e houver tela, aguarda o usuário logar."""
    if not await _is_login_required(page):
        return True

    if settings.headless:
        msg = "Sessão não autenticada no TaskPulse (HEADLESS=true). Abra com tela para fazer login."
        logger.warning(msg)
        if notifier:
            await notifier.send(f"🔐 [TaskPulse] {msg}")
        return False

    msg = "Login necessário! Faça login na janela do navegador que foi aberta (aguardando até 5 min)..."
    logger.warning(msg)
    if notifier:
        await notifier.send("🔐 [TaskPulse] Login necessário no navegador do centralrr. Entre na sua conta para continuar.")

    waited = 0
    while waited < wait_timeout_seconds:
        await asyncio.sleep(3)
        waited += 3
        current_url = page.url or ""
        if _is_authenticated_url(current_url):
            logger.info("Login detectado (%s)! Indo para %s", current_url, settings.surfing_url)
            await page.goto(settings.surfing_url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(2)
            return not await _is_login_required(page)

    logger.warning("Tempo limite de espera para login atingido (%ds).", wait_timeout_seconds)
    return False


async def _needs_human_intervention(page: Any) -> str | None:
    """Verifica sinais simples de verificação humana (CAPTCHA)."""
    try:
        body_text = (await page.locator("body").inner_text()).lower()
    except Exception:
        return None
    if any(token in body_text for token in ("captcha", "verify you are human", "cloudflare")):
        return "Verificação humana / CAPTCHA detectado. Pausa automática para resolução manual."

    return None


async def _try_start_youtube_player(task_page: Any) -> None:
    """Tenta iniciar o vídeo do YouTube na aba da tarefa sem forçar proteções."""
    await asyncio.sleep(random.uniform(1.5, 3.0))

    # Tenta clicar no botão de play comum em embeds/YouTube
    for selector in (
        "button.ytp-large-play-button",
        "button[aria-label*='Reproduzir' i]",
        "button[aria-label*='Play' i]",
        "iframe[src*='youtube']",
    ):
        locator = task_page.locator(selector).first
        try:
            if await locator.count() > 0 and await locator.is_visible():
                await locator.click(timeout=3000)
                logger.info("Clique de play enviado (%s).", selector)
                return
        except Exception:
            continue

    # Fallback leve: envia tecla 'k' (atalho padrão de play/pause do YouTube)
    try:
        await task_page.keyboard.press("k")
    except Exception:
        pass


async def _gentle_human_presence(task_page: Any, total_wait: float, kind: TaskKind) -> None:
    """Mantém a aba ativa e simula presença leve durante o tempo de espera."""
    if kind == "youtube":
        await _try_start_youtube_player(task_page)

    elapsed = 0.0
    while elapsed < total_wait:
        chunk = min(random.uniform(4.0, 9.0), total_wait - elapsed)
        await asyncio.sleep(chunk)
        elapsed += chunk

        if kind == "navigation" and elapsed < total_wait - 2.0:
            try:
                delta_y = random.randint(120, 360)
                await task_page.mouse.wheel(0, delta_y)
            except Exception:
                pass


async def _extract_tasks(page: Any) -> list[tuple[SurfingTask, Any]]:
    """Lê as linhas da tabela de tarefas em /tasks/surfing/."""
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
        start_btn = row.get_by_role("button", name=re.compile(r"Iniciar", re.IGNORECASE)).first

        if await start_btn.count() == 0:
            continue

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
) -> int:
    """Executa um ciclo inteligente na página 'Navegue e assista'."""
    list_page = context.pages[0] if context.pages else await context.new_page()
    logger.info("Abrindo lista de tarefas: %s", settings.surfing_url)
    await list_page.goto(settings.surfing_url, wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(random.uniform(1.5, 3.0))

    if not await _ensure_logged_in(list_page, settings, notifier=notifier):
        return 0

    alert = await _needs_human_intervention(list_page)
    if alert:
        logger.warning(alert)
        if notifier:
            await notifier.send(f"[TaskPulse] {alert}")
        return 0

    if settings.dry_run:
        logger.warning(
            "[MODO SIMULAÇÃO] DRY_RUN=true no .env — o robô apenas lista/simula e NÃO clica em Iniciar. "
            "Para executar tarefas reais, mude DRY_RUN=false no .env."
        )

    candidates = await _extract_tasks(list_page)
    eligible = [(task, btn) for task, btn in candidates if _is_task_eligible(task, settings)]
    logger.info("Tarefas encontradas: %d | Elegíveis pelos filtros: %d", len(candidates), len(eligible))

    processed = 0
    for task, start_btn in eligible:
        if supabase and not await supabase.is_device_enabled():
            logger.info("Execução interrompida: PC desativado pelo painel.")
            await supabase.send_heartbeat("Pausado pelo painel")
            break

        allowed, reason = storage.can_run_more(
            max_per_hour=settings.max_tasks_per_hour,
            max_per_day=settings.max_tasks_per_day,
        )
        if not allowed:
            logger.info("Cota atingida durante o ciclo: %s", reason)
            if notifier:
                await notifier.send(f"[TaskPulse] {reason}")
            break

        extra, total_wait = compute_human_wait_seconds(
            task.duration_seconds,
            settings.extra_wait_min_seconds,
            settings.extra_wait_max_seconds,
        )

        if settings.dry_run:
            logger.info(
                "[DRY-RUN] %s (%s) | pedido=%ds + extra=%.1fs -> total=%.1fs | $%.4f",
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
                details=f"Simulado {task.duration_seconds}s + {extra}s = {total_wait}s",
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
        try:
            async with context.expect_page(timeout=15000) as new_page_info:
                await start_btn.click()

            task_page = await new_page_info.value
            await task_page.bring_to_front()
            await task_page.wait_for_load_state("domcontentloaded", timeout=20000)

            await _gentle_human_presence(task_page, total_wait, task.kind)

            await task_page.close()
            await list_page.bring_to_front()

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
            await list_page.bring_to_front()

    return processed
