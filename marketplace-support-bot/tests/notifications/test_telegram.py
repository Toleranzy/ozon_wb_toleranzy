from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from marketbot.connectors.mock import MockMarketplaceClient
from marketbot.db.repository import MessageRepository
from marketbot.db.telegram_edits import TelegramEditRepository
from marketbot.domain.models import (
    InboundEvent,
    Marketplace,
    MessageKind,
    MessageStatus,
    PolicyDecision,
    RiskLevel,
    RouteAction,
)
from marketbot.mock_api.main import create_app
from marketbot.notifications.base import FakeOperatorNotifier, OperatorNotification
from marketbot.notifications.telegram import TelegramOperatorNotifier
from marketbot.services.processor import MessageProcessor
from marketbot.services.telegram_operator import TelegramOperatorController


def notification() -> OperatorNotification:
    return OperatorNotification(
        message_id="message-123",
        event=InboundEvent(
            marketplace=Marketplace.OZON,
            external_id="external-1",
            kind=MessageKind.QUESTION,
            text="Подойдёт <модель>?",
        ),
        decision=PolicyDecision(
            scenario_id="test",
            action=RouteAction.REQUIRE_APPROVAL,
            risk=RiskLevel.MEDIUM,
            reason="Нужна <проверка>",
            draft_text="Уточните модель & характеристики.",
        ),
        status=MessageStatus.PENDING_APPROVAL,
    )


@pytest.mark.asyncio
async def test_telegram_sends_escaped_card_with_buttons() -> None:
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    notifier = TelegramOperatorNotifier(
        bot_token=SecretStr("fake-token"),
        chat_id="42",
        base_url="http://telegram.mock",
        transport=httpx.MockTransport(handler),
    )
    try:
        await notifier.notify(notification())
    finally:
        await notifier.close()

    payload = json.loads(requests[0].content)
    assert payload["chat_id"] == "42"
    assert "&lt;модель&gt;" in payload["text"]
    callbacks = [
        button["callback_data"]
        for row in payload["reply_markup"]["inline_keyboard"]
        for button in row
    ]
    assert callbacks == [
        "approve:message-123",
        "reject:message-123",
        "edit:message-123",
    ]


@pytest.mark.asyncio
async def test_telegram_long_poll_and_callback_acknowledgement() -> None:
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/getUpdates"):
            return httpx.Response(200, json={"ok": True, "result": [{"update_id": 7}]})
        return httpx.Response(200, json={"ok": True, "result": True})

    notifier = TelegramOperatorNotifier(
        bot_token=SecretStr("fake-token"),
        chat_id="42",
        base_url="http://telegram.mock",
        transport=httpx.MockTransport(handler),
    )
    try:
        updates = await notifier.get_updates(offset=5, long_poll_seconds=0)
        await notifier.answer_callback("callback-7", "Готово", show_alert=True)
    finally:
        await notifier.close()

    assert updates == [{"update_id": 7}]
    poll_payload = json.loads(requests[0].content)
    assert poll_payload["offset"] == 5
    callback_payload = json.loads(requests[1].content)
    assert callback_payload["callback_query_id"] == "callback-7"
    assert callback_payload["show_alert"] is True


@pytest.mark.asyncio
async def test_processor_notifies_operator(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    notifier = FakeOperatorNotifier()
    processor = MessageProcessor(session_factory, notifier=notifier)
    created, status = await processor.process_event(
        InboundEvent(
            marketplace=Marketplace.OZON,
            external_id="notify-1",
            kind=MessageKind.QUESTION,
            text="Как оформить возврат?",
        )
    )
    assert created is True
    assert status is MessageStatus.PENDING_APPROVAL
    assert len(notifier.notifications) == 1
    assert notifier.notifications[0].message_id


class CallbackBot:
    def __init__(self, update: dict[str, Any]) -> None:
        self.update = update
        self.chat_id = "42"
        self.answers: list[tuple[str, str, bool]] = []
        self.texts: list[str] = []
        self.notifications: list[OperatorNotification] = []

    async def get_updates(
        self, *, offset: int | None, long_poll_seconds: int = 25
    ) -> list[dict[str, Any]]:
        return [self.update]

    async def answer_callback(
        self, callback_query_id: str, text: str, *, show_alert: bool = False
    ) -> None:
        self.answers.append((callback_query_id, text, show_alert))

    async def send_text(self, text: str) -> None:
        self.texts.append(text)

    async def notify(self, item: OperatorNotification) -> None:
        self.notifications.append(item)


@pytest.mark.asyncio
async def test_telegram_approve_callback_runs_approval_flow(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    event = InboundEvent(
        marketplace=Marketplace.OZON,
        external_id="callback-approve",
        kind=MessageKind.QUESTION,
        text="Как оформить возврат?",
    )
    await MessageProcessor(session_factory).process_event(event)
    async with session_factory() as session:
        record = await MessageRepository(session).get_by_external("ozon", event.external_id)
        assert record is not None
        message_id = record.id

    bot = CallbackBot(
        {
            "update_id": 10,
            "callback_query": {
                "id": "callback-1",
                "data": f"approve:{message_id}",
                "message": {"chat": {"id": 42}},
            },
        }
    )
    gateway = MockMarketplaceClient(
        "http://marketplace.mock",
        transport=httpx.ASGITransport(app=create_app([])),
    )
    controller = TelegramOperatorController(
        session_factory,
        gateway,
        bot,  # type: ignore[arg-type]
        publish_mode="mock",
    )
    try:
        next_offset = await controller.poll_once(long_poll_seconds=0)
    finally:
        await gateway.close()

    assert next_offset == 11
    assert bot.answers[0][0] == "callback-1"
    assert "одобрен" in bot.answers[0][1]
    async with session_factory() as session:
        updated = await MessageRepository(session).get(message_id)
        assert updated is not None
        assert updated.status == MessageStatus.PUBLISHED.value


@pytest.mark.asyncio
async def test_telegram_edit_flow_saves_text_and_sends_updated_card(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    event = InboundEvent(
        marketplace=Marketplace.OZON,
        external_id="callback-edit",
        kind=MessageKind.QUESTION,
        text="Как оформить возврат?",
    )
    await MessageProcessor(session_factory).process_event(event)
    async with session_factory() as session:
        record = await MessageRepository(session).get_by_external("ozon", event.external_id)
        assert record is not None
        message_id = record.id

    bot = CallbackBot({})
    gateway = MockMarketplaceClient(
        "http://marketplace.mock",
        transport=httpx.ASGITransport(app=create_app([])),
    )
    controller = TelegramOperatorController(
        session_factory,
        gateway,
        bot,  # type: ignore[arg-type]
        publish_mode="mock",
    )
    try:
        await controller.handle_update(
            {
                "callback_query": {
                    "id": "edit-1",
                    "data": f"edit:{message_id}",
                    "message": {"chat": {"id": 42}},
                }
            }
        )
        await controller.handle_update(
            {
                "message": {
                    "chat": {"id": 42},
                    "text": "Здравствуйте! Возврат можно оформить через личный кабинет Ozon.",
                }
            }
        )
    finally:
        await gateway.close()

    assert "Отправьте новый текст" in bot.answers[0][1]
    assert bot.texts == ["Черновик сохранён. Проверьте обновлённую карточку."]
    assert len(bot.notifications) == 1
    assert bot.notifications[0].decision.draft_text == (
        "Здравствуйте! Возврат можно оформить через личный кабинет Ozon."
    )
    async with session_factory() as session:
        updated = await MessageRepository(session).get(message_id)
        assert updated is not None
        assert updated.draft_text == bot.notifications[0].decision.draft_text
        assert updated.status == MessageStatus.PENDING_APPROVAL.value


@pytest.mark.asyncio
async def test_telegram_edit_blocks_unsafe_text_and_keeps_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    event = InboundEvent(
        marketplace=Marketplace.OZON,
        external_id="callback-edit-blocked",
        kind=MessageKind.QUESTION,
        text="Как оформить возврат?",
    )
    await MessageProcessor(session_factory).process_event(event)
    async with session_factory() as session:
        record = await MessageRepository(session).get_by_external("ozon", event.external_id)
        assert record is not None
        message_id = record.id
        original_draft = record.draft_text

    bot = CallbackBot({})
    gateway = MockMarketplaceClient(
        "http://marketplace.mock",
        transport=httpx.ASGITransport(app=create_app([])),
    )
    controller = TelegramOperatorController(
        session_factory,
        gateway,
        bot,  # type: ignore[arg-type]
        publish_mode="mock",
    )
    try:
        await controller.handle_update(
            {
                "callback_query": {
                    "id": "edit-unsafe",
                    "data": f"edit:{message_id}",
                    "message": {"chat": {"id": 42}},
                }
            }
        )
        await controller.handle_update(
            {
                "message": {
                    "chat": {"id": 42},
                    "text": "Если удалите отзыв, мы одобрим возврат.",
                }
            }
        )
    finally:
        await gateway.close()

    assert "заблокирован" in bot.texts[-1]
    assert bot.notifications == []
    async with session_factory() as session:
        updated = await MessageRepository(session).get(message_id)
        assert updated is not None
        assert updated.draft_text == original_draft
        assert await TelegramEditRepository(session).get("42") is not None


@pytest.mark.asyncio
async def test_telegram_help_status_and_idle_cancel(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await MessageProcessor(session_factory).process_event(
        InboundEvent(
            marketplace=Marketplace.OZON,
            external_id="commands-1",
            kind=MessageKind.QUESTION,
            text="Как оформить возврат?",
        )
    )
    bot = CallbackBot({})
    gateway = MockMarketplaceClient(
        "http://marketplace.mock",
        transport=httpx.ASGITransport(app=create_app([])),
    )
    controller = TelegramOperatorController(
        session_factory,
        gateway,
        bot,  # type: ignore[arg-type]
        publish_mode="mock",
    )
    try:
        for command in ("/help", "/status", "/cancel"):
            await controller.handle_update(
                {"message": {"chat": {"id": 42}, "text": command}}
            )
    finally:
        await gateway.close()

    assert "кнопки" in bot.texts[0]
    assert "ожидают проверки: 1" in bot.texts[1]
    assert bot.texts[2] == "Активного редактирования нет."


@pytest.mark.asyncio
async def test_telegram_edit_ignores_other_chat_and_supports_cancel(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    event = InboundEvent(
        marketplace=Marketplace.OZON,
        external_id="callback-edit-cancel",
        kind=MessageKind.QUESTION,
        text="Как оформить возврат?",
    )
    await MessageProcessor(session_factory).process_event(event)
    async with session_factory() as session:
        record = await MessageRepository(session).get_by_external("ozon", event.external_id)
        assert record is not None
        message_id = record.id
        original_draft = record.draft_text

    bot = CallbackBot({})
    gateway = MockMarketplaceClient(
        "http://marketplace.mock",
        transport=httpx.ASGITransport(app=create_app([])),
    )
    controller = TelegramOperatorController(
        session_factory,
        gateway,
        bot,  # type: ignore[arg-type]
        publish_mode="mock",
    )
    try:
        await controller.handle_update(
            {
                "callback_query": {
                    "id": "edit-cancel",
                    "data": f"edit:{message_id}",
                    "message": {"chat": {"id": 42}},
                }
            }
        )
        await controller.handle_update(
            {"message": {"chat": {"id": 777}, "text": "Чужое изменение"}}
        )
        await controller.handle_update({"message": {"chat": {"id": 42}, "text": "/cancel"}})
    finally:
        await gateway.close()

    assert bot.texts == ["Редактирование отменено."]
    async with session_factory() as session:
        updated = await MessageRepository(session).get(message_id)
        assert updated is not None
        assert updated.draft_text == original_draft
        assert await TelegramEditRepository(session).get("42") is None
