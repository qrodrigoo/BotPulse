"""Gerenciador de navegador Playwright otimizado para baixo consumo de RAM."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator


LOW_MEM_CHROMIUM_ARGS = [
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-background-networking",
    "--disable-extensions",
]


@asynccontextmanager
async def open_persistent_browser(
    profile_dir: Path,
    headless: bool = False,
    executable_path: str | None = None,
) -> AsyncIterator[object]:
    """Abre um único contexto persistente do Chromium para reaproveitar sessão."""
    from playwright.async_api import async_playwright

    profile_dir.mkdir(parents=True, exist_ok=True)
    launch_kwargs: dict[str, object] = {
        "user_data_dir": str(profile_dir),
        "headless": headless,
        "args": LOW_MEM_CHROMIUM_ARGS,
        "viewport": {"width": 1280, "height": 720},
    }
    if executable_path:
        launch_kwargs["executable_path"] = executable_path

    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(**launch_kwargs)
        try:
            yield context
        finally:
            await context.close()
