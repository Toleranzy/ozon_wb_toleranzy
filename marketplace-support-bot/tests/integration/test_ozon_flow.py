from __future__ import annotations

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from marketbot.connectors.ozon import OzonClient, OzonInboxGateway
from marketbot.db.repository import MessageRepository
from marketbot.domain.models import MessageStatus
from marketbot.mock_api.ozon import create_app
from marketbot.services.approval import ApprovalService
from marketbot.services.processor import MessageProcessor


@pytest.mark.integration
@pytest.mark.asyncio
async def test_ozon_read_flow_is_idempotent(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    client = OzonClient(
        base_url="http://ozon.mock",
        client_id="mock-client",
        question_read_key=SecretStr("question-read"),
        review_read_key=SecretStr("review-read"),
        transport=httpx.ASGITransport(app=create_app()),
    )
    gateway = OzonInboxGateway(client)
    processor = MessageProcessor(session_factory)
    try:
        first = await processor.poll_once(gateway)
        second = await processor.poll_once(gateway)
    finally:
        await gateway.close()

    assert first.fetched == 2
    assert first.created == 2
    assert second.fetched == 2
    assert second.duplicates == 2


@pytest.mark.integration
@pytest.mark.asyncio
async def test_ozon_approval_publishes_through_guarded_write_gateway(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    app = create_app()
    client = OzonClient(
        base_url="http://ozon.mock",
        client_id="mock-client",
        question_read_key=SecretStr("question-read"),
        review_read_key=SecretStr("review-read"),
        question_write_key=SecretStr("question-write"),
        review_write_key=SecretStr("review-write"),
        write_enabled=True,
        transport=httpx.ASGITransport(app=app),
    )
    gateway = OzonInboxGateway(client)
    try:
        await MessageProcessor(session_factory).poll_once(gateway)
        async with session_factory() as session:
            records = await MessageRepository(session).list()
            question = next(record for record in records if record.kind == "question")
            assert question.status == MessageStatus.PENDING_APPROVAL.value
            result = await ApprovalService(
                session, gateway, publish_mode="ozon"
            ).approve(question.id)
            assert result.publication_id == "answer-1"
            assert question.status == MessageStatus.PUBLISHED.value
    finally:
        await gateway.close()

    assert app.state.question_answers[0]["question_id"] == "ozon-question-1"
