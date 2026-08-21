from __future__ import annotations

import asyncio

from marketbot.config import Settings
from marketbot.domain.models import (
    InboundEvent,
    Marketplace,
    MessageKind,
    MessageStatus,
    PolicyDecision,
    RiskLevel,
    RouteAction,
)
from marketbot.notifications.base import OperatorNotification
from marketbot.notifications.telegram import TelegramOperatorNotifier


async def async_main() -> int:
    settings = Settings()
    if settings.telegram_bot_token is None or settings.telegram_chat_id is None:
        print("CONFIG — задайте TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID в .env")
        return 2
    notifier = TelegramOperatorNotifier(
        bot_token=settings.telegram_bot_token,
        chat_id=settings.telegram_chat_id,
        base_url=settings.telegram_base_url,
    )
    notification = OperatorNotification(
        message_id="telegram-smoke",
        event=InboundEvent(
            marketplace=Marketplace.OZON,
            external_id="telegram-smoke",
            kind=MessageKind.QUESTION,
            text="Тестовое обращение: подойдёт ли товар для моего устройства?",
        ),
        decision=PolicyDecision(
            scenario_id="telegram_smoke",
            action=RouteAction.REQUIRE_APPROVAL,
            risk=RiskLevel.MEDIUM,
            reason="Проверка доставки карточки оператору.",
            draft_text="Здравствуйте! Уточните, пожалуйста, точную модель устройства.",
        ),
        status=MessageStatus.PENDING_APPROVAL,
    )
    try:
        await notifier.notify(notification)
    finally:
        await notifier.close()
    print("OK — тестовая карточка отправлена в Telegram")
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(async_main()))


if __name__ == "__main__":
    main()
