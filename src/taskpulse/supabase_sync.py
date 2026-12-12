"""Sincronização leve com a Supabase via REST API (httpx) sem dependências extras."""

from datetime import datetime, timezone
import logging
import os
import httpx

logger = logging.getLogger(__name__)


def _read_linux_ram_percent() -> float | None:
    """Lê uso de RAM em % direto de /proc/meminfo (Linux)."""
    try:
        info: dict[str, int] = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                parts = line.split(":")
                if len(parts) == 2:
                    key = parts[0].strip()
                    value_kb = int(parts[1].strip().split()[0])
                    info[key] = value_kb
        total = info.get("MemTotal")
        available = info.get("MemAvailable")
        if total and available is not None:
            return round(((total - available) / total) * 100.0, 1)
    except Exception:
        return None
    return None


def _read_linux_cpu_percent() -> float | None:
    """Estima uso de CPU em % usando load average de 1 min dividido pelos núcleos."""
    try:
        load1 = os.getloadavg()[0]
        cores = os.cpu_count() or 1
        return round(min(100.0, (load1 / cores) * 100.0), 1)
    except Exception:
        return None


class SupabaseSync:
    """Envia heartbeat, lê comando Ativar/Desativar e registra tarefas na Supabase."""

    def __init__(self, url: str, anon_key: str, device_id: str = "centralrr") -> None:
        self.url = url.rstrip("/")
        self.anon_key = anon_key
        self.device_id = device_id

    @property
    def enabled(self) -> bool:
        return bool(self.url and self.anon_key)

    def _headers(self) -> dict[str, str]:
        return {
            "apikey": self.anon_key,
            "Authorization": f"Bearer {self.anon_key}",
            "Content-Type": "application/json",
        }

    async def is_device_enabled(self) -> bool:
        """Verifica no painel se o PC está autorizado a rodar."""
        if not self.enabled:
            return True

        endpoint = f"{self.url}/rest/v1/device_control"
        params = {"device_id": f"eq.{self.device_id}", "select": "enabled"}
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(endpoint, headers=self._headers(), params=params)
                resp.raise_for_status()
                rows = resp.json()
                if rows:
                    return bool(rows[0].get("enabled", True))
        except Exception as exc:
            logger.warning("Não foi possível consultar status na Supabase: %s", exc)
        return True

    async def send_heartbeat(self, current_action: str) -> None:
        """Atualiza status, CPU, RAM e último sinal do PC na Supabase."""
        if not self.enabled:
            return

        endpoint = f"{self.url}/rest/v1/device_control"
        headers = {**self._headers(), "Prefer": "resolution=merge-duplicates"}
        payload = {
            "device_id": self.device_id,
            "cpu_percent": _read_linux_cpu_percent(),
            "ram_percent": _read_linux_ram_percent(),
            "current_action": current_action,
            "last_heartbeat": datetime.now(timezone.utc).isoformat(),
        }
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(endpoint, headers=headers, json=payload)
                resp.raise_for_status()
        except Exception as exc:
            logger.warning("Falha ao enviar heartbeat para Supabase: %s", exc)

    async def log_task(
        self,
        category: str,
        status: str,
        reward_usd: float = 0.0,
        task_ref: str | None = None,
        title: str | None = None,
        details: str | None = None,
    ) -> None:
        """Registra tarefa concluída ou falha na tabela task_logs."""
        if not self.enabled:
            return

        endpoint = f"{self.url}/rest/v1/task_logs"
        payload = {
            "device_id": self.device_id,
            "category": category,
            "task_ref": task_ref,
            "title": title,
            "reward_usd": reward_usd,
            "status": status,
            "details": details,
        }
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(endpoint, headers=self._headers(), json=payload)
                resp.raise_for_status()
        except Exception as exc:
            logger.warning("Falha ao registrar tarefa na Supabase: %s", exc)
