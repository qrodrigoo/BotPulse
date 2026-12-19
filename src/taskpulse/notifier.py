"""Notificador via Telegram com suporte a alertas e botões interativos."""

import asyncio
import logging
from typing import Awaitable, Callable
import httpx

logger = logging.getLogger(__name__)
# Evita spam de URLs HTTP (e exposição do token do bot) nos logs da interface
logging.getLogger("httpx").setLevel(logging.WARNING)


class TelegramNotifier:
    """Envia alertas de status, ganhos e perguntas interativas de CAPTCHA."""

    def __init__(self, bot_token: str, chat_id: str) -> None:
        self.bot_token = bot_token
        self.chat_id = str(chat_id)

    @property
    def enabled(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    def _api(self, method: str) -> str:
        return f"https://api.telegram.org/bot{self.bot_token}/{method}"

    async def send(self, message: str) -> bool:
        """Envia mensagem de texto simples via Bot API do Telegram."""
        if not self.enabled:
            return False

        payload = {"chat_id": self.chat_id, "text": message}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(self._api("sendMessage"), json=payload)
                response.raise_for_status()
            return True
        except Exception as exc:
            logger.warning("Falha ao enviar alerta Telegram: %s", exc)
            return False

    async def _get_last_update_id(self, client: httpx.AsyncClient) -> int:
        try:
            resp = await client.get(self._api("getUpdates"), params={"timeout": 1})
            resp.raise_for_status()
            results = resp.json().get("result", [])
            if results:
                return int(results[-1]["update_id"])
        except Exception:
            pass
        return 0

    async def ask_captcha_decision(
        self,
        timeout_seconds: int = 600,
        check_cleared: Callable[[], Awaitable[bool]] | None = None,
    ) -> str:
        """Envia pergunta interativa com botões 'Vou resolver' / 'Não vou resolver'.

        Se 'check_cleared' retornar True enquanto aguarda resposta, retorna 'cleared'.
        Retorna 'resolve', 'stop' ou 'cleared'.
        """
        if not self.enabled:
            return "stop"

        async with httpx.AsyncClient(timeout=15.0) as client:
            last_id = await self._get_last_update_id(client)
            payload = {
                "chat_id": self.chat_id,
                "text": (
                    "🚨 CAPTCHA ainda ativo no centralrr!\n"
                    "O que você quer fazer?\n"
                    "(Se ele sumir sozinho, eu continuo automático.)"
                ),
                "reply_markup": {
                    "inline_keyboard": [
                        [
                            {"text": "✅ Vou resolver", "callback_data": "captcha_resolve"},
                            {"text": "🛑 Não vou resolver", "callback_data": "captcha_stop"},
                        ]
                    ]
                },
            }
            try:
                resp = await client.post(self._api("sendMessage"), json=payload)
                resp.raise_for_status()
            except Exception as exc:
                logger.warning("Falha ao enviar pergunta de CAPTCHA: %s", exc)
                return "stop"

            waited = 0
            offset = last_id + 1 if last_id else None
            while waited < timeout_seconds:
                if check_cleared is not None:
                    try:
                        if await check_cleared():
                            return "cleared"
                    except Exception:
                        pass

                try:
                    params: dict[str, object] = {"timeout": 3}
                    if offset is not None:
                        params["offset"] = offset
                    upd = await client.get(self._api("getUpdates"), params=params)
                    upd.raise_for_status()
                    for item in upd.json().get("result", []):
                        offset = int(item["update_id"]) + 1
                        cb = item.get("callback_query")
                        if not cb:
                            continue
                        if str(cb.get("from", {}).get("id", "")) != self.chat_id:
                            continue
                        data = cb.get("data")
                        await client.post(
                            self._api("answerCallbackQuery"),
                            json={"callback_query_id": cb["id"]},
                        )
                        if data == "captcha_resolve":
                            return "resolve"
                        if data == "captcha_stop":
                            return "stop"
                except Exception as exc:
                    logger.debug("Erro ao aguardar resposta no Telegram: %s", exc)
                await asyncio.sleep(1)
                waited += 4

        return "stop"
