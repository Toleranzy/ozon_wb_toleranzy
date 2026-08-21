from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import marketbot.api.main as api_main
from marketbot.connectors.mock import MockMarketplaceClient
from marketbot.db.session import session_dependency
from marketbot.services.processor import MessageProcessor


async def _api_client(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[httpx.AsyncClient]:
    async def override_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    api_main.app.dependency_overrides[session_dependency] = override_session
    transport = httpx.ASGITransport(app=api_main.app)
    async with httpx.AsyncClient(base_url="http://api.local", transport=transport) as client:
        yield client
    api_main.app.dependency_overrides.clear()


@pytest.mark.integration
async def test_health_list_approve_and_guardrails(
    session_factory: async_sessionmaker[AsyncSession],
    mock_gateway: MockMarketplaceClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await MessageProcessor(session_factory).poll_once(mock_gateway)
    monkeypatch.setattr(
        api_main,
        "get_settings",
        lambda: SimpleNamespace(mock_marketplace_url="http://mock.local", publish_mode="mock"),
    )
    monkeypatch.setattr(api_main, "publication_gateway", lambda _: mock_gateway)

    async for client in _api_client(session_factory):
        live = await client.get("/health/live")
        ready = await client.get("/health/ready")
        listing = await client.get("/messages", params={"limit": 20})

        assert live.json() == {"status": "ok"}
        assert ready.json() == {"status": "ready"}
        assert listing.status_code == 200
        assert len(listing.json()) == 6

        positive = next(item for item in listing.json() if item["external_id"] == "wb-review-001")
        approved = await client.post(f"/messages/{positive['id']}/approve")
        assert approved.status_code == 200
        assert approved.json()["status"] == "published"

        repeated = await client.post(f"/messages/{positive['id']}/approve")
        assert repeated.status_code == 409

        compatibility = next(
            item for item in listing.json() if item["external_id"] == "wb-question-002"
        )
        blocked = await client.post(
            f"/messages/{compatibility['id']}/approve",
            json={"edited_text": "Мы вернём деньги, если вы удалите отзыв."},
        )
        assert blocked.status_code == 409
        assert "guardrails" in blocked.json()["detail"]

        missing = await client.post("/messages/missing-id/approve")
        assert missing.status_code == 404


@pytest.mark.integration
async def test_reject_endpoint_is_stateful(
    session_factory: async_sessionmaker[AsyncSession],
    mock_gateway: MockMarketplaceClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await MessageProcessor(session_factory).poll_once(mock_gateway)
    monkeypatch.setattr(
        api_main,
        "get_settings",
        lambda: SimpleNamespace(mock_marketplace_url="http://mock.local", publish_mode="mock"),
    )
    monkeypatch.setattr(api_main, "publication_gateway", lambda _: mock_gateway)

    async for client in _api_client(session_factory):
        listing = (await client.get("/messages")).json()
        target = next(item for item in listing if item["external_id"] == "ozon-review-002")

        rejected = await client.post(f"/messages/{target['id']}/reject")
        assert rejected.status_code == 200
        assert rejected.json() == {"status": "rejected"}

        repeated = await client.post(f"/messages/{target['id']}/reject")
        assert repeated.status_code == 409

        missing = await client.post("/messages/missing-id/reject")
        assert missing.status_code == 404
