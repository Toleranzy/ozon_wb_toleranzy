from __future__ import annotations

import html
from typing import Any

import httpx
from pydantic import SecretStr

from marketbot.notifications.base import NotificationError, OperatorNotification


class TelegramOperatorNotifier:
    def __init__(
        self,
        *,
        bot_token: SecretStr,
        chat_id: str,
        base_url: str = "https://api.telegram.org",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._token = bot_token
        self._chat_id = chat_id
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            transport=transport,
            timeout=httpx.Timeout(40.0),
        )

    @property
    def chat_id(self) -> str:
        return self._chat_id

    async def notify(self, notification: OperatorNotification) -> None:
        await self._call("sendMessage", self._payload(notification))

    async def get_updates(
        self, *, offset: int | None, long_poll_seconds: int = 25
    ) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {
            "timeout": long_poll_seconds,
            "allowed_updates": ["callback_query", "message"],
        }
        if offset is not None:
            payload["offset"] = offset
        data = await self._call("getUpdates", payload)
        result = data.get("result")
        if not isinstance(result, list) or not all(isinstance(item, dict) for item in result):
            raise NotificationError("Telegram returned invalid updates")
        return result

    async def answer_callback(
        self,
        callback_query_id: str,
        text: str,
        *,
        show_alert: bool = False,
    ) -> None:
        await self._call(
            "answerCallbackQuery",
            {
                "callback_query_id": callback_query_id,
                "text": text[:200],
                "show_alert": show_alert,
            },
        )

    async def send_text(self, text: str) -> None:
        await self._call(
            "sendMessage",
            {
                "chat_id": self._chat_id,
                "text": text,
            },
        )

    async def _call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        response = await self._client.post(
            f"/bot{self._token.get_secret_value()}/{method}",
            json=payload,
        )
        if response.status_code >= 400:
            raise NotificationError(f"Telegram request failed with HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise NotificationError("Telegram returned invalid JSON") from exc
        if not isinstance(data, dict) or data.get("ok") is not True:
            raise NotificationError("Telegram rejected the request")
        return data

    async def close(self) -> None:
        await self._client.aclose()

    def _payload(self, notification: OperatorNotification) -> dict[str, Any]:
        event = notification.event
        decision = notification.decision
        rating = f"\nОценка: {event.rating}/5" if event.rating else ""
        draft = decision.draft_text or "— черновика нет —"
        text = (
            f"<b>{html.escape(event.marketplace.value.upper())}: "
            f"{html.escape(event.kind.value)}</b>\n"
            f"Статус: <code>{html.escape(notification.status.value)}</code>{rating}\n"
            f"Риск: <code>{html.escape(decision.risk.value)}</code>\n\n"
            f"<b>Покупатель</b>\n{html.escape(event.text)}\n\n"
            f"<b>Черновик</b>\n{html.escape(draft)}\n\n"
            f"<i>{html.escape(decision.reason)}</i>"
        )
        return {
            "chat_id": self._chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": {
                "inline_keyboard": [
                    [
                        {
                            "text": "✅ Одобрить",
                            "callback_data": f"approve:{notification.message_id}",
                        },
                        {
                            "text": "❌ Отклонить",
                            "callback_data": f"reject:{notification.message_id}",
                        },
                    ],
                    [
                        {
                            "text": "✏️ Открыть для правки",
                            "callback_data": f"edit:{notification.message_id}",
                        }
                    ],
                ]
            },
        }
