from __future__ import annotations

import os
from pathlib import Path

import yaml
from fastapi import FastAPI
from pydantic import BaseModel

from marketbot.domain.models import InboundEvent, PublicationRequest, PublicationResult


class MockPublication(BaseModel):
    publication_id: str
    duplicate: bool = False
    marketplace: str
    external_id: str
    kind: str
    text: str
    idempotency_key: str


class MockMarketplaceState:
    def __init__(self, events: list[InboundEvent]) -> None:
        self.events = events
        self.publications: dict[str, MockPublication] = {}


def _load_default_events() -> list[InboundEvent]:
    fixture_path = Path(os.getenv("MOCK_FIXTURE_PATH", "tests/fixtures/mock_events.yaml"))
    if not fixture_path.exists():
        return []
    with fixture_path.open(encoding="utf-8") as fixture:
        raw = yaml.safe_load(fixture) or []
    return [InboundEvent.model_validate(item) for item in raw]


def create_app(events: list[InboundEvent] | None = None) -> FastAPI:
    app = FastAPI(title="Mock Marketplace", version="0.1.0")
    state = MockMarketplaceState(events if events is not None else _load_default_events())
    app.state.marketplace = state

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/v1/events", response_model=list[InboundEvent])
    async def list_events() -> list[InboundEvent]:
        # Repetition is intentional: it continuously exercises inbox deduplication.
        return state.events

    @app.get("/v1/publications", response_model=list[MockPublication])
    async def list_publications() -> list[MockPublication]:
        return list(state.publications.values())

    @app.post("/v1/publications", response_model=PublicationResult)
    async def create_publication(request: PublicationRequest) -> PublicationResult:
        existing = state.publications.get(request.idempotency_key)
        if existing is not None:
            return PublicationResult(
                publication_id=existing.publication_id,
                duplicate=True,
            )
        result = PublicationResult(
            publication_id=f"mock-pub-{len(state.publications) + 1}",
            duplicate=False,
        )
        state.publications[request.idempotency_key] = MockPublication(
            publication_id=result.publication_id,
            marketplace=request.marketplace.value,
            external_id=request.external_id,
            kind=request.kind.value,
            text=request.text,
            idempotency_key=request.idempotency_key,
        )
        return result

    @app.post("/v1/reset")
    async def reset() -> dict[str, int]:
        state.publications.clear()
        return {"publications": 0}

    return app


app = create_app()
