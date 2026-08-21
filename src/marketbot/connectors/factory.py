import asyncio

from marketbot.config import Settings
from marketbot.connectors.base import MarketplaceGateway
from marketbot.connectors.mock import MockMarketplaceClient
from marketbot.connectors.ozon import OzonInboxGateway
from marketbot.connectors.ozon import client_from_settings as ozon_client
from marketbot.connectors.wildberries import WildberriesGateway
from marketbot.connectors.wildberries import client_from_settings as wildberries_client
from marketbot.domain.models import InboundEvent, Marketplace, PublicationRequest, PublicationResult


class MarketplacePublicationRouter:
    def __init__(self, settings: Settings) -> None:
        self._ozon = OzonInboxGateway(ozon_client(settings))
        self._wildberries = WildberriesGateway(wildberries_client(settings))

    async def fetch_events(self) -> list[InboundEvent]:
        raise RuntimeError("Publication router cannot be used as an inbox")

    async def publish(self, request: PublicationRequest) -> PublicationResult:
        if request.marketplace is Marketplace.OZON:
            return await self._ozon.publish(request)
        return await self._wildberries.publish(request)

    async def close(self) -> None:
        await asyncio.gather(self._ozon.close(), self._wildberries.close())


def inbox_gateway(settings: Settings) -> MarketplaceGateway:
    if settings.inbox_mode == "ozon":
        return OzonInboxGateway(ozon_client(settings))
    if settings.inbox_mode == "wildberries":
        return WildberriesGateway(wildberries_client(settings))
    return MockMarketplaceClient(settings.mock_marketplace_url)


def publication_gateway(settings: Settings) -> MarketplaceGateway:
    if settings.publish_mode == "marketplaces":
        return MarketplacePublicationRouter(settings)
    if settings.publish_mode == "ozon":
        return OzonInboxGateway(ozon_client(settings))
    if settings.publish_mode == "wildberries":
        return WildberriesGateway(wildberries_client(settings))
    return MockMarketplaceClient(settings.mock_marketplace_url)
