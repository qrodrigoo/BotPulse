"""Automação por visão de tela (OCR) + mouse/teclado para Linux Mint XFCE (X11).

Funciona direto no Chromium normal já logado, sem flags de automação de navegador.
"""

import asyncio
from dataclasses import dataclass
import logging
import random
import re
import subprocess
import time
from typing import Any, Literal

from taskpulse.config import Settings
from taskpulse.notifier import TelegramNotifier
from taskpulse.storage import TaskStorage
from taskpulse.supabase_sync import SupabaseSync

logger = logging.getLogger(__name__)

TaskKind = Literal["navigation", "youtube"]

_DURATION_RE = re.compile(r"(\d+)\s*(?:seg|s|sec)", re.IGNORECASE)
_REWARD_RE = re.compile(r"\$?\s*(0[.,]\d{3,5})")
_CAPTCHA_KEYWORDS = (
    "captcha",
    "verify you are human",
    "não sou um robô",
    "nao sou um robo",
    "i'm not a robot",
    "cloudflare",
    "selecione todas as imagens",
)


class BotStoppedByUser(Exception):
    """Sinaliza parada total solicitada pelo usuário via Telegram."""


@dataclass(frozen=True)
class VisibleTask:
    """Tarefa detectada visualmente na tela."""

    title: str
    kind: TaskKind
    duration_seconds: int
    reward_usd: float
    btn_x: int
    btn_y: int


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


def _run_cmd(cmd: list[str]) -> str:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        return res.stdout.strip()
    except Exception:
        return ""


def get_active_window_title() -> str:
    """Retorna o título da janela ativa no X11."""
    return _run_cmd(["xdotool", "getactivewindow", "getwindowname"])


def _paste_text(text: str) -> None:
    """Copia o texto para a área de transferência e cola com Ctrl+V (independe do layout ABNT2/PT)."""
    import tkinter as tk
    import pyautogui

    root = tk.Tk()
    root.withdraw()
    root.clipboard_clear()
    root.clipboard_append(text)
    root.update()
    time.sleep(0.1)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.1)
    root.destroy()


def focus_chromium_window(surfing_url: str) -> None:
    """Foca (ou abre) o Chromium normal e garante a janela maximizada."""
    win_id = _run_cmd(["xdotool", "search", "--onlyvisible", "--class", "chromium"]).splitlines()
    if not win_id:
        win_id = _run_cmd(["xdotool", "search", "--onlyvisible", "--class", "google-chrome"]).splitlines()

    if win_id:
        target = win_id[0]
        _run_cmd(["xdotool", "windowactivate", "--sync", target])
        _run_cmd(["xdotool", "windowraise", target])
    else:
        subprocess.Popen(["chromium", surfing_url], start_new_session=True)
        time.sleep(5)


def _capture_screen_ocr() -> tuple[int, int, str, list[dict[str, Any]]]:
    """Captura a tela principal com pré-processamento para tema escuro e retorna OCR."""
    import mss
    from PIL import Image, ImageOps
    import pytesseract

    with mss.mss() as sct:
        monitor = sct.monitors[1]
        raw = sct.grab(monitor)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    # Tema escuro -> converte para texto escuro em fundo claro e amplia 2x para o Tesseract
    gray = ImageOps.grayscale(img)
    inverted = ImageOps.invert(gray)
    enhanced = ImageOps.autocontrast(inverted)
    scale = 2
    upscaled = enhanced.resize((raw.size[0] * scale, raw.size[1] * scale), Image.Resampling.BILINEAR)

    data = pytesseract.image_to_data(upscaled, lang="por+eng", output_type=pytesseract.Output.DICT)
    words: list[dict[str, Any]] = []
    full_parts: list[str] = []

    for i, txt in enumerate(data["text"]):
        clean = txt.strip()
        if not clean:
            continue
        full_parts.append(clean)
        words.append(
            {
                "text": clean,
                "x": int(data["left"][i]) // scale,
                "y": int(data["top"][i]) // scale,
                "w": int(data["width"][i]) // scale,
                "h": int(data["height"][i]) // scale,
            }
        )

    return raw.size[0], raw.size[1], " ".join(full_parts).lower(), words


def _has_captcha(full_text: str) -> bool:
    return any(token in full_text for token in _CAPTCHA_KEYWORDS)


async def _handle_captcha_if_present(
    notifier: TelegramNotifier | None,
    supabase: SupabaseSync | None,
) -> bool:
    """Verifica se há CAPTCHA na tela e conduz o fluxo interativo no Telegram.

    Retorna True se estiver tudo limpo para continuar.
    """
    _, _, full_text, _ = _capture_screen_ocr()
    if not _has_captcha(full_text):
        return True

    logger.warning("CAPTCHA detectado na tela! Aguardando 15s para checar se some sozinho...")
    if notifier:
        await notifier.send("⚠️ CAPTCHA detectado na tela! Aguardando 15s para ver se some sozinho...")

    await asyncio.sleep(15)
    _, _, retry_text, _ = _capture_screen_ocr()
    if not _has_captcha(retry_text):
        logger.info("CAPTCHA sumiu sozinho! Continuando...")
        if notifier:
            await notifier.send("✅ CAPTCHA sumiu sozinho! Continuando normalmente.")
        return True

    if not notifier or not notifier.enabled:
        logger.warning("CAPTCHA persistente e Telegram inativo. Pausando.")
        return False

    decision = await notifier.ask_captcha_decision()
    if decision == "stop":
        logger.warning("Usuário optou por NÃO resolver. Encerrando bot.")
        await notifier.send("🛑 Bot parado conforme solicitado. Inicie novamente quando quiser.")
        if supabase:
            await supabase.send_heartbeat("Parado pelo usuário (CAPTCHA)")
        raise BotStoppedByUser()

    await notifier.send("⏳ Ok! Aguardando você resolver o CAPTCHA na tela do centralrr...")
    while True:
        await asyncio.sleep(3)
        _, _, check_text, _ = _capture_screen_ocr()
        if not _has_captcha(check_text):
            await notifier.send("✅ CAPTCHA resolvido! Retomando tarefas.")
            return True


def _extract_visible_tasks(width: int, words: list[dict[str, Any]]) -> list[VisibleTask]:
    """Agrupa palavras por linha horizontal e localiza botões 'Iniciar'."""
    rows: list[list[dict[str, Any]]] = []
    for w in sorted(words, key=lambda item: (item["y"], item["x"])):
        placed = False
        for row in rows:
            if abs(row[0]["y"] - w["y"]) <= 18:
                row.append(w)
                placed = True
                break
        if not placed:
            rows.append([w])

    tasks: list[VisibleTask] = []
    for row in rows:
        row_sorted = sorted(row, key=lambda item: item["x"])
        row_text = " ".join(w["text"] for w in row_sorted)
        iniciar_word = next(
            (
                w
                for w in row_sorted
                if any(tok in re.sub(r"[^a-z0-9]", "", w["text"].lower()) for tok in ("iniciar", "lniciar", "inic1ar"))
                and w["x"] > int(width * 0.55)
            ),
            None,
        )
        if not iniciar_word:
            continue

        lowered = row_text.lower()
        kind: TaskKind = "youtube" if ("visualiza" in lowered or "youtube" in lowered) else "navigation"
        duration = parse_duration_seconds(row_text) or 30
        reward = parse_reward_usd(row_text) or 0.0010
        title = row_text.split("Iniciar")[0].strip()[:60] or f"Tarefa {duration}s"

        btn_x = iniciar_word["x"] + iniciar_word["w"] // 2
        btn_y = iniciar_word["y"] + iniciar_word["h"] // 2
        tasks.append(VisibleTask(title=title, kind=kind, duration_seconds=duration, reward_usd=reward, btn_x=btn_x, btn_y=btn_y))

    return tasks


def _close_extra_popups_keep_viewer() -> None:
    """Fecha eventuais abas de anúncio/popup abertas por cima do TaskPulse Viewer."""
    import pyautogui

    for _ in range(3):
        title = get_active_window_title().lower()
        if "taskpulse viewer" in title or "microtarefas" in title:
            return
        pyautogui.hotkey("ctrl", "w")
        time.sleep(0.8)


def _return_to_surfing_list() -> None:
    """Fecha a aba da tarefa (e popups extras) até voltar à lista de surfing."""
    import pyautogui

    for _ in range(4):
        title = get_active_window_title().lower()
        if "microtarefas" in title or "tasks/surfing" in title:
            return
        pyautogui.hotkey("ctrl", "w")
        time.sleep(0.8)


async def run_desktop_surfing_cycle(
    settings: Settings,
    storage: TaskStorage,
    notifier: TelegramNotifier | None = None,
    supabase: SupabaseSync | None = None,
) -> int:
    """Executa um ciclo visual (mouse + teclado + OCR) em /tasks/surfing/."""
    import pyautogui

    pyautogui.FAILSAFE = True

    focus_chromium_window(settings.surfing_url)
    await asyncio.sleep(1.0)

    # Garante que está na página de surfing
    title = get_active_window_title().lower()
    if "microtarefas" not in title and "taskpulse" not in title:
        pyautogui.hotkey("ctrl", "l")
        await asyncio.sleep(0.3)
        _paste_text(settings.surfing_url)
        pyautogui.press("enter")
        await asyncio.sleep(3.5)

    if not await _handle_captcha_if_present(notifier, supabase):
        return 0

    width, height, _, words = _capture_screen_ocr()
    tasks = _extract_visible_tasks(width, words)
    eligible = [
        t
        for t in tasks
        if t.reward_usd >= settings.min_reward_usd
        and ((t.kind == "navigation" and settings.enable_navigation_tasks) or (t.kind == "youtube" and settings.enable_youtube_tasks))
    ]
    logger.info("Visão de tela: %d botões 'Iniciar' encontrados | %d elegíveis.", len(tasks), len(eligible))

    if not eligible:
        # Atualiza a lista com F5 para checar novas tarefas no próximo ciclo
        pyautogui.press("f5")
        return 0

    task = eligible[0]
    extra, total_wait = compute_human_wait_seconds(
        task.duration_seconds,
        settings.extra_wait_min_seconds,
        settings.extra_wait_max_seconds,
    )

    if settings.dry_run:
        logger.info(
            "[DRY-RUN] Apontando mouse para '%s' (%s) em (%d, %d) | %ds + %.1fs = %.1fs | $%.4f",
            task.title,
            task.kind,
            task.btn_x,
            task.btn_y,
            task.duration_seconds,
            extra,
            total_wait,
            task.reward_usd,
        )
        pyautogui.moveTo(task.btn_x, task.btn_y, duration=0.6)
        storage.record_task(f"desktop:{task.kind}", "dry_run", task.reward_usd, details="Simulação visual")
        return 1

    try:
        pyautogui.moveTo(task.btn_x, task.btn_y, duration=random.uniform(0.35, 0.75))
        pyautogui.click()
        await asyncio.sleep(2.5)

        _close_extra_popups_keep_viewer()

        if task.kind == "youtube":
            # Clica no botão central de play do YouTube para iniciar o vídeo e o cronômetro
            play_x = width // 2
            play_y = int(height * 0.45)
            pyautogui.moveTo(play_x, play_y, duration=random.uniform(0.3, 0.6))
            pyautogui.click()
            await asyncio.sleep(1.0)

        elapsed = 0.0
        while elapsed < total_wait:
            if not await _handle_captcha_if_present(notifier, supabase):
                _return_to_surfing_list()
                return 0

            _close_extra_popups_keep_viewer()
            chunk = min(random.uniform(4.0, 8.0), total_wait - elapsed)
            await asyncio.sleep(chunk)
            elapsed += chunk

            if task.kind == "navigation" and elapsed < total_wait - 2.0:
                pyautogui.scroll(random.randint(-300, -120))

        _return_to_surfing_list()

        storage.record_task(
            category=f"desktop:{task.kind}",
            status="completed",
            reward_usd=task.reward_usd,
            details=f"Aguardado {total_wait}s (base {task.duration_seconds}s + {extra}s)",
        )
        if supabase:
            await supabase.log_task(
                category=f"desktop:{task.kind}",
                status="completed",
                reward_usd=task.reward_usd,
                title=task.title,
                details=f"Aguardado {total_wait}s",
            )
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
        return 1

    except BotStoppedByUser:
        raise
    except Exception as exc:
        logger.warning("Falha na execução desktop '%s': %s", task.title, exc)
        storage.record_task(f"desktop:{task.kind}", "failed", 0.0, details=str(exc))
        if notifier:
            await notifier.send(f"⚠️ Falha na tarefa '{task.title}': {exc}")
        _return_to_surfing_list()
        return 0
