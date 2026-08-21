from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from marketbot.connectors.mock import MockMarketplaceClient
from marketbot.db.repository import MessageRepository
from marketbot.domain.models import (
    InboundEvent,
    Marketplace,
    MessageKind,
    MessageStatus,
    PublicationRequest,
    PublicationResult,
)
from marketbot.drafting.base import GeneratedDraft, SourceCitation
from marketbot.services.approval import ApprovalService, InvalidMessageStateError
from marketbot.services.processor import MessageProcessor


@pytest.mark.integration
async def test_poll_deduplicate_approve_and_publish(
    session_factory: async_sessionmaker[AsyncSession],
    mock_gateway: MockMarketplaceClient,
) -> None:
    processor = MessageProcessor(session_factory)

    first = await processor.poll_once(mock_gateway)
    second = await processor.poll_once(mock_gateway)

    assert first.fetched == 6
    assert first.created == 6
    assert first.pending_approval == 3
    assert first.escalated == 2
    assert first.blocked == 1
    assert second.created == 0
    assert second.duplicates == 6

    async with session_factory() as session:
        records = await MessageRepository(session).list()
        assert len(records) == 6
        positive = next(item for item in records if item.external_id == "wb-review-001")
        assert positive.status == MessageStatus.PENDING_APPROVAL.value

        result = await ApprovalService(
            session,
            mock_gateway,
            publish_mode="mock",
        ).approve(positive.id)

        assert result.duplicate is False
        assert positive.status == MessageStatus.PUBLISHED.value
        assert positive.publication_id == "mock-pub-1"

        receipt = (await mock_gateway.list_publications())[0]
        assert receipt["external_id"] == positive.external_id
        assert receipt["kind"] == "review"
        assert receipt["text"] == positive.final_text
        assert receipt["idempotency_key"] == "wildberries:wb-review-001"

        with pytest.raises(InvalidMessageStateError):
            await ApprovalService(
                session,
                mock_gateway,
                publish_mode="mock",
            ).approve(positive.id)


class LostResponseGateway:
    def __init__(self, inner: MockMarketplaceClient) -> None:
        self.inner = inner
        self.first_call = True

    async def fetch_events(self) -> list[object]:
        return []

    async def publish(self, request: PublicationRequest) -> PublicationResult:
        result = await self.inner.publish(request)
        if self.first_call:
            self.first_call = False
            raise TimeoutError("simulated lost response after accepted publication")
        return result

    async def close(self) -> None:
        return None


class ResearchGenerator:
    async def generate(self, event: InboundEvent, decision: object) -> GeneratedDraft:
        return GeneratedDraft(
            text=f"Проверяем информацию для товара {event.product_id}.",
            confidence=0.7,
            needs_operator=True,
            rationale="Использован сайт производителя.",
            sources=[
                SourceCitation(
                    title="Производитель",
                    url="https://manufacturer.example/item",
                )
            ],
        )

    async def close(self) -> None:
        return None


@pytest.mark.integration
async def test_unknown_scenario_uses_research_and_requires_approval(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    event = InboundEvent(
        marketplace=Marketplace.OZON,
        external_id="unknown-research-1",
        kind=MessageKind.QUESTION,
        text="Какой коэффициент преломления у этой детали?",
        product_id="SKU-OPTICS-1",
    )
    created, status = await MessageProcessor(
        session_factory, draft_generator=ResearchGenerator()
    ).process_event(event)
    assert created is True
    assert status is MessageStatus.PENDING_APPROVAL
    async with session_factory() as session:
        record = await MessageRepository(session).get_by_external("ozon", event.external_id)
        assert record is not None
        assert record.draft_text == "Проверяем информацию для товара SKU-OPTICS-1."
        assert "https://manufacturer.example/item" in (record.decision_reason or "")


@pytest.mark.integration
async def test_lost_response_retries_with_same_idempotency_key(
    session_factory: async_sessionmaker[AsyncSession],
    mock_gateway: MockMarketplaceClient,
) -> None:
    processor = MessageProcessor(session_factory)
    await processor.poll_once(mock_gateway)
    unreliable = LostResponseGateway(mock_gateway)

    async with session_factory() as session:
        records = await MessageRepository(session).list()
        positive = next(item for item in records if item.external_id == "wb-review-001")
        service = ApprovalService(session, unreliable, publish_mode="mock")

        with pytest.raises(TimeoutError):
            await service.approve(positive.id)
        assert positive.status == MessageStatus.PUBLISH_FAILED.value

        recovered = await service.approve(positive.id)
        assert recovered.duplicate is True
        assert positive.status == MessageStatus.PUBLISHED.value
        assert positive.publication_id == "mock-pub-1"
