from __future__ import annotations

from typing import Any

import httpx

from marketbot.domain.models import InboundEvent, PublicationRequest, PublicationResult


class MockMarketplaceClient:
    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            transport=transport,
            timeout=httpx.Timeout(5.0),
        )

    async def fetch_events(self) -> list[InboundEvent]:
        response = await self._client.get("/v1/events")
        response.raise_for_status()
        return [InboundEvent.model_validate(item) for item in response.json()]

    async def publish(self, request: PublicationRequest) -> PublicationResult:
        response = await self._client.post("/v1/publications", json=request.model_dump(mode="json"))
        response.raise_for_status()
        return PublicationResult.model_validate(response.json())

    async def list_publications(self) -> list[dict[str, Any]]:
        """Return mock receipts for assertions and local diagnostics."""
        response = await self._client.get("/v1/publications")
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            raise ValueError("Mock marketplace returned invalid publication receipts")
        return data

    async def close(self) -> None:
        await self._client.aclose()
