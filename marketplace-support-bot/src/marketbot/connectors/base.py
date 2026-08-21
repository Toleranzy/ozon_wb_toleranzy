from __future__ import annotations

from typing import Protocol

from marketbot.domain.models import InboundEvent, PublicationRequest, PublicationResult


class MarketplaceGateway(Protocol):
    async def fetch_events(self) -> list[InboundEvent]: ...

    async def publish(self, request: PublicationRequest) -> PublicationResult: ...

    async def close(self) -> None: ...
