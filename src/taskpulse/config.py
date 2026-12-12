"""Configurações centralizadas carregadas de variáveis de ambiente (.env)."""

from dataclasses import dataclass
import os
from pathlib import Path
from dotenv import load_dotenv


def _as_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "sim", "on"}


@dataclass(frozen=True)
class Settings:
    """Parâmetros de execução, limites e caminhos locais."""

    base_url: str
    hub_url: str
    surfing_url: str
    headless: bool
    dry_run: bool
    max_tasks_per_hour: int
    max_tasks_per_day: int
    min_delay_seconds: int
    max_delay_seconds: int
    extra_wait_min_seconds: float
    extra_wait_max_seconds: float
    loop_interval_seconds: int
    min_reward_usd: float
    enable_browse_watch: bool
    enable_navigation_tasks: bool
    enable_youtube_tasks: bool
    enable_social_tasks: bool
    data_dir: Path
    browser_profile_dir: Path
    browser_executable_path: str
    db_path: Path
    telegram_bot_token: str
    telegram_chat_id: str
    device_id: str
    supabase_url: str
    supabase_anon_key: str

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_chat_id)

    @property
    def supabase_enabled(self) -> bool:
        return bool(self.supabase_url and self.supabase_anon_key)


def load_settings(env_path: Path | None = None) -> Settings:
    """Carrega configurações do arquivo .env (se existir) e do ambiente."""
    load_dotenv(dotenv_path=env_path)

    data_dir = Path(os.getenv("DATA_DIR", "data"))
    browser_profile_dir = Path(
        os.getenv("BROWSER_PROFILE_DIR", str(data_dir / "browser_profile"))
    )
    db_path = Path(os.getenv("DB_PATH", str(data_dir / "taskpulse.db")))

    return Settings(
        base_url=os.getenv("TASKPULSE_BASE_URL", "https://taskpul.se").rstrip("/"),
        hub_url=os.getenv("TASKPULSE_HUB_URL", "https://taskpul.se/dashboard/tasker/"),
        surfing_url=os.getenv("TASKPULSE_SURFING_URL", "https://taskpul.se/tasks/surfing/"),
        headless=_as_bool(os.getenv("HEADLESS"), False),
        dry_run=_as_bool(os.getenv("DRY_RUN"), True),
        max_tasks_per_hour=int(os.getenv("MAX_TASKS_PER_HOUR", "15")),
        max_tasks_per_day=int(os.getenv("MAX_TASKS_PER_DAY", "80")),
        min_delay_seconds=int(os.getenv("MIN_DELAY_SECONDS", "8")),
        max_delay_seconds=int(os.getenv("MAX_DELAY_SECONDS", "22")),
        extra_wait_min_seconds=float(os.getenv("EXTRA_WAIT_MIN_SECONDS", "2.0")),
        extra_wait_max_seconds=float(os.getenv("EXTRA_WAIT_MAX_SECONDS", "8.0")),
        loop_interval_seconds=int(os.getenv("LOOP_INTERVAL_SECONDS", "180")),
        min_reward_usd=float(os.getenv("MIN_REWARD_USD", "0.001")),
        enable_browse_watch=_as_bool(os.getenv("ENABLE_BROWSE_WATCH"), True),
        enable_navigation_tasks=_as_bool(os.getenv("ENABLE_NAVIGATION_TASKS"), True),
        enable_youtube_tasks=_as_bool(os.getenv("ENABLE_YOUTUBE_TASKS"), True),
        enable_social_tasks=_as_bool(os.getenv("ENABLE_SOCIAL_TASKS"), False),
        data_dir=data_dir,
        browser_profile_dir=browser_profile_dir,
        browser_executable_path=os.getenv("BROWSER_EXECUTABLE_PATH", "").strip(),
        db_path=db_path,
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", "").strip(),
        device_id=os.getenv("DEVICE_ID", "centralrr").strip() or "centralrr",
        supabase_url=os.getenv("SUPABASE_URL", "").strip(),
        supabase_anon_key=os.getenv("SUPABASE_ANON_KEY", "").strip(),
    )
