"""Notificador opcional via Telegram para alertas no celular."""

import logging
import httpx

logger = logging.getLogger(__name__)


class TelegramNotifier:
    """Envia alertas de status, pausas por verificação humana e resumos."""

    def __init__(self, bot_token: str, chat_id: str) -> None:
        self.bot_token = bot_token
        self.chat_id = chat_id

    @property
    def enabled(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    async def send(self, message: str) -> bool:
        """Envia mensagem de texto simples via Bot API do Telegram."""
        if not self.enabled:
            return False

        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = {"chat_id": self.chat_id, "text": message}

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(url, json=payload)
                response.raise_for_status()
            return True
        except Exception as exc:
            logger.warning("Falha ao enviar alerta Telegram: %s", exc)
            return False
