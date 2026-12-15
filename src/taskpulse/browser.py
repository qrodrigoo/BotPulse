"""Gerenciador do navegador real conectado via CDP (sem flags de automação)."""

import asyncio
from contextlib import asynccontextmanager
import logging
from pathlib import Path
import shutil
import subprocess
from typing import AsyncIterator

import httpx

logger = logging.getLogger(__name__)

DEFAULT_CDP_PORT = 9222


def _find_browser_executable(custom_path: str | None = None) -> str | None:
    if custom_path:
        return custom_path
    for candidate in ("chromium", "chromium-browser", "google-chrome"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


async def _is_cdp_ready(port: int) -> bool:
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            resp = await client.get(f"http://127.0.0.1:{port}/json/version")
            return resp.status_code == 200
    except Exception:
        return False


@asynccontextmanager
async def open_persistent_browser(
    profile_dir: Path,
    headless: bool = False,
    executable_path: str | None = None,
    cdp_port: int = DEFAULT_CDP_PORT,
) -> AsyncIterator[object]:
    """Abre o Chromium real com Remote Debugging e conecta o Playwright via CDP.

    Isso evita o bloqueio do Google OAuth e permite ler o HTML/DOM completo da página.
    """
    from playwright.async_api import async_playwright

    profile_dir.mkdir(parents=True, exist_ok=True)
    exe = _find_browser_executable(executable_path)

    spawned_proc: subprocess.Popen[bytes] | None = None
    if not await _is_cdp_ready(cdp_port):
        if exe:
            args = [
                exe,
                f"--remote-debugging-port={cdp_port}",
                f"--user-data-dir={profile_dir.resolve()}",
                "--no-first-run",
                "--no-default-browser-check",
            ]
            if headless:
                args.append("--headless=new")
            logger.info("Iniciando navegador real (%s) na porta CDP %d...", exe, cdp_port)
            spawned_proc = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            for _ in range(25):
                if await _is_cdp_ready(cdp_port):
                    break
                await asyncio.sleep(0.4)

    async with async_playwright() as p:
        if await _is_cdp_ready(cdp_port):
            browser = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{cdp_port}")
            context = browser.contexts[0] if browser.contexts else await browser.new_context()
            try:
                yield context
            finally:
                await browser.close()
                if spawned_proc and spawned_proc.poll() is None:
                    spawned_proc.terminate()
        else:
            # Fallback para Chromium do Playwright se não houver binário do sistema
            context = await p.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=headless,
                ignore_default_args=["--enable-automation"],
                viewport={"width": 1280, "height": 720},
            )
            try:
                yield context
            finally:
                await context.close()
