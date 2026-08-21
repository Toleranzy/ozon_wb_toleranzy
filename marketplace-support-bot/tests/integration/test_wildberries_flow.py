from __future__ import annotations

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from marketbot.connectors.wildberries import WildberriesClient, WildberriesGateway
from marketbot.db.repository import MessageRepository
from marketbot.domain.models import (
    InboundEvent,
    MessageStatus,
    PublicationRequest,
    PublicationResult,
)
from marketbot.mock_api.wildberries import create_app
from marketbot.services.approval import ApprovalService, InvalidMessageStateError
from marketbot.services.processor import MessageProcessor


@pytest.mark.integration
@pytest.mark.asyncio
async def test_wildberries_read_approve_publish_and_deduplicate(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    app = create_app()
    gateway = WildberriesGateway(
        WildberriesClient(
            base_url="http://wb.mock",
            read_token=SecretStr("wb-read"),
            write_token=SecretStr("wb-write"),
            write_enabled=True,
            transport=httpx.ASGITransport(app=app),
        )
    )
    processor = MessageProcessor(session_factory)
    try:
        first = await processor.poll_once(gateway)
        second = await processor.poll_once(gateway)
        assert first.fetched == 2
        assert first.created == 2
        assert second.duplicates == 2

        async with session_factory() as session:
            records = await MessageRepository(session).list()
            question = next(record for record in records if record.kind == "question")
            result = await ApprovalService(
                session, gateway, publish_mode="wildberries"
            ).approve(question.id)
            assert result.publication_id == "wb:question:wb-question-1"
            assert question.status == MessageStatus.PUBLISHED.value
            with pytest.raises(InvalidMessageStateError):
                await ApprovalService(
                    session, gateway, publish_mode="wildberries"
                ).approve(question.id)
    finally:
        await gateway.close()

    assert len(app.state.question_answers) == 1


class LostWildberriesResponse:
    def __init__(self, inner: WildberriesGateway) -> None:
        self.inner = inner

    async def fetch_events(self) -> list[InboundEvent]:
        return await self.inner.fetch_events()

    async def publish(self, request: PublicationRequest) -> PublicationResult:
        await self.inner.publish(request)
        raise TimeoutError("simulated lost response after WB accepted publication")

    async def close(self) -> None:
        return None


@pytest.mark.integration
@pytest.mark.asyncio
async def test_wildberries_ambiguous_write_is_not_blindly_retried(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    app = create_app()
    gateway = WildberriesGateway(
        WildberriesClient(
            base_url="http://wb.mock",
            read_token=SecretStr("wb-read"),
            write_token=SecretStr("wb-write"),
            write_enabled=True,
            transport=httpx.ASGITransport(app=app),
        )
    )
    unreliable = LostWildberriesResponse(gateway)
    try:
        await MessageProcessor(session_factory).poll_once(gateway)
        async with session_factory() as session:
            records = await MessageRepository(session).list()
            question = next(record for record in records if record.kind == "question")
            service = ApprovalService(session, unreliable, publish_mode="wildberries")
            with pytest.raises(TimeoutError):
                await service.approve(question.id)
            assert question.status == MessageStatus.PUBLISH_FAILED.value
            with pytest.raises(InvalidMessageStateError):
                await service.approve(question.id)
    finally:
        await gateway.close()

    assert len(app.state.question_answers) == 1
