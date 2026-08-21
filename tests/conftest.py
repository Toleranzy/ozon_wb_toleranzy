from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
import yaml
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from marketbot.connectors.mock import MockMarketplaceClient
from marketbot.db.base import Base
from marketbot.domain.models import InboundEvent
from marketbot.mock_api.main import create_app

FIXTURE_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def mock_events() -> list[InboundEvent]:
    with (FIXTURE_DIR / "mock_events.yaml").open(encoding="utf-8") as fixture:
        return [InboundEvent.model_validate(item) for item in yaml.safe_load(fixture)]


@pytest_asyncio.fixture
async def session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest_asyncio.fixture
async def mock_gateway(
    mock_events: list[InboundEvent],
) -> AsyncIterator[MockMarketplaceClient]:
    app = create_app(mock_events)
    transport = httpx.ASGITransport(app=app)
    client = MockMarketplaceClient("http://mock.local", transport=transport)
    yield client
    await client.close()
