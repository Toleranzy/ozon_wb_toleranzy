from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import SecretStr

from marketbot.config import Settings
from marketbot.domain.models import (
    InboundEvent,
    Marketplace,
    MessageKind,
    PublicationRequest,
    PublicationResult,
)

JsonObject = dict[str, Any]
Sleep = Callable[[float], Awaitable[None]]


class OzonError(RuntimeError):
    """Base error safe to expose in diagnostics (credentials are never included)."""


class OzonConfigurationError(OzonError):
    pass


class OzonAuthenticationError(OzonError):
    pass


class OzonPermissionError(OzonError):
    pass


class OzonRateLimitError(OzonError):
    pass


class OzonServerError(OzonError):
    pass


class OzonTransportError(OzonError):
    pass


class OzonProtocolError(OzonError):
    pass


class OzonWriteDisabledError(OzonError):
    pass


@dataclass(frozen=True, slots=True)
class OzonPage:
    items: list[JsonObject]
    next_cursor: str | None = None


class OzonClient:
    def __init__(
        self,
        *,
        base_url: str,
        client_id: str | None,
        question_read_key: SecretStr | None = None,
        review_read_key: SecretStr | None = None,
        product_read_key: SecretStr | None = None,
        question_write_key: SecretStr | None = None,
        review_write_key: SecretStr | None = None,
        write_enabled: bool = False,
        retry_attempts: int = 3,
        retry_backoff_seconds: float = 0.25,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._client_id = client_id
        self._keys = {
            "question_read": question_read_key,
            "review_read": review_read_key,
            "product_read": product_read_key,
            "question_write": question_write_key,
            "review_write": review_write_key,
        }
        self._write_enabled = write_enabled
        self._retry_attempts = retry_attempts
        self._retry_backoff_seconds = retry_backoff_seconds
        self._sleep = sleep
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            transport=transport,
            timeout=httpx.Timeout(10.0),
        )

    async def list_questions(self, *, limit: int = 100, last_id: str = "") -> OzonPage:
        payload: JsonObject = {
            "filter": {"status": "NEW"},
            "last_id": last_id,
            "limit": limit,
        }
        data = await self._post("/v1/question/list", payload, scope="question_read")
        return self._page(data, ("questions",), ("result", "questions"), ("result", "items"))

    async def list_reviews(self, *, limit: int = 100, last_id: str = "") -> OzonPage:
        payload: JsonObject = {
            "filter": {"is_answered": False},
            "last_id": last_id,
            "limit": limit,
            "sort_dir": "DESC",
        }
        data = await self._post("/v2/review/list", payload, scope="review_read")
        return self._page(data, ("result", "reviews"), ("reviews",), ("result", "items"))

    async def list_products(self, *, limit: int = 100, last_id: str = "") -> OzonPage:
        payload: JsonObject = {
            "filter": {"visibility": "ALL"},
            "last_id": last_id,
            "limit": limit,
        }
        data = await self._post("/v3/product/list", payload, scope="product_read")
        return self._page(data, ("result", "items"), ("items",))

    async def create_question_answer(
        self,
        *,
        question_id: str,
        text: str,
        sku: int | None = None,
    ) -> JsonObject:
        self._require_writes()
        payload: JsonObject = {"question_id": question_id, "text": text}
        if sku is not None:
            payload["sku"] = sku
        return await self._post("/v1/question/answer/create", payload, scope="question_write")

    async def create_review_comment(self, *, review_id: str, text: str) -> JsonObject:
        self._require_writes()
        return await self._post(
            "/v1/review/comment/create",
            {"review_id": review_id, "text": text},
            scope="review_write",
        )

    async def close(self) -> None:
        await self._client.aclose()

    def _require_writes(self) -> None:
        if not self._write_enabled:
            raise OzonWriteDisabledError("Ozon writes are disabled by OZON_WRITE_ENABLED")

    async def _post(self, path: str, payload: JsonObject, *, scope: str) -> JsonObject:
        headers = self._headers(scope)
        for attempt in range(1, self._retry_attempts + 1):
            try:
                response = await self._client.post(path, json=payload, headers=headers)
            except httpx.TransportError as exc:
                if attempt == self._retry_attempts:
                    raise OzonTransportError("Ozon API transport failure") from exc
                await self._sleep(self._backoff(attempt))
                continue

            if response.status_code in {429} or response.status_code >= 500:
                if attempt < self._retry_attempts:
                    await self._sleep(self._retry_delay(response, attempt))
                    continue
            self._raise_for_status(response)
            try:
                data = response.json()
            except ValueError as exc:
                raise OzonProtocolError("Ozon API returned invalid JSON") from exc
            if not isinstance(data, dict):
                raise OzonProtocolError("Ozon API returned a non-object response")
            return data
        raise AssertionError("retry loop ended unexpectedly")

    def _headers(self, scope: str) -> dict[str, str]:
        key = self._keys[scope]
        if not self._client_id:
            raise OzonConfigurationError("OZON_CLIENT_ID is not configured")
        if key is None or not key.get_secret_value():
            raise OzonConfigurationError(f"Ozon API key for scope {scope} is not configured")
        return {
            "Client-Id": self._client_id,
            "Api-Key": key.get_secret_value(),
            "Content-Type": "application/json",
        }

    def _backoff(self, attempt: int) -> float:
        return self._retry_backoff_seconds * (2.0 ** max(attempt - 1, 0))

    def _retry_delay(self, response: httpx.Response, attempt: int) -> float:
        retry_after = response.headers.get("Retry-After")
        if retry_after is not None:
            try:
                return max(0.0, min(float(retry_after), 30.0))
            except ValueError:
                pass
        return self._backoff(attempt)

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        status = response.status_code
        if status < 400:
            return
        message = f"Ozon API request failed with HTTP {status}"
        error: type[OzonError]
        if status == 401:
            error = OzonAuthenticationError
        elif status == 403:
            error = OzonPermissionError
        elif status == 429:
            error = OzonRateLimitError
        elif status >= 500:
            error = OzonServerError
        else:
            error = OzonError
        raise error(message)

    @classmethod
    def _page(cls, data: JsonObject, *item_paths: tuple[str, ...]) -> OzonPage:
        items: list[JsonObject] | None = None
        for path in item_paths:
            candidate = cls._dig(data, path)
            if isinstance(candidate, list):
                if not all(isinstance(item, dict) for item in candidate):
                    raise OzonProtocolError("Ozon API item list contains invalid entries")
                items = candidate
                break
        if items is None:
            raise OzonProtocolError("Ozon API response does not contain an item list")
        cursor = cls._dig(data, ("result", "last_id")) or data.get("last_id")
        return OzonPage(items=items, next_cursor=str(cursor) if cursor else None)

    @staticmethod
    def _dig(data: Mapping[str, Any], path: tuple[str, ...]) -> Any:
        current: Any = data
        for key in path:
            if not isinstance(current, Mapping):
                return None
            current = current.get(key)
        return current


class OzonInboxGateway:
    def __init__(self, client: OzonClient, *, page_size: int = 100, max_pages: int = 20) -> None:
        self._client = client
        self._page_size = page_size
        self._max_pages = max_pages

    async def fetch_events(self) -> list[InboundEvent]:
        questions, reviews = await asyncio.gather(
            self._collect(self._client.list_questions),
            self._collect(self._client.list_reviews),
        )
        return [self._question(item) for item in questions] + [
            self._review(item) for item in reviews
        ]

    async def publish(self, request: PublicationRequest) -> PublicationResult:
        if request.marketplace is not Marketplace.OZON:
            raise OzonProtocolError("Ozon gateway received a non-Ozon publication")
        if request.kind is MessageKind.QUESTION:
            data = await self._client.create_question_answer(
                question_id=request.external_id,
                text=request.text,
            )
            publication_id = self._publication_id(data, "answer_id")
        else:
            data = await self._client.create_review_comment(
                review_id=request.external_id,
                text=request.text,
            )
            publication_id = self._publication_id(data, "comment_id")
        return PublicationResult(publication_id=publication_id)

    async def close(self) -> None:
        await self._client.close()

    @staticmethod
    def _publication_id(data: JsonObject, key: str) -> str:
        result = data.get("result")
        value = result.get(key) if isinstance(result, dict) else data.get(key)
        if value is None or not str(value).strip():
            raise OzonProtocolError(f"Ozon write response is missing {key}")
        return str(value)

    async def _collect(
        self,
        fetch_page: Callable[..., Awaitable[OzonPage]],
    ) -> list[JsonObject]:
        cursor = ""
        seen_cursors: set[str] = set()
        items: list[JsonObject] = []
        for _ in range(self._max_pages):
            page = await fetch_page(limit=self._page_size, last_id=cursor)
            if cursor and page.next_cursor == cursor:
                break
            items.extend(page.items)
            if not page.next_cursor or page.next_cursor in seen_cursors:
                break
            seen_cursors.add(page.next_cursor)
            cursor = page.next_cursor
        return items

    @staticmethod
    def _question(item: JsonObject) -> InboundEvent:
        external_id = OzonInboxGateway._required_string(item, "id", "question_id")
        text = OzonInboxGateway._required_string(item, "text", "question_text")
        product_id = OzonInboxGateway._optional_string(item, "sku", "product_id")
        return InboundEvent(
            marketplace=Marketplace.OZON,
            external_id=external_id,
            kind=MessageKind.QUESTION,
            text=text,
            product_id=product_id,
            metadata={"source": "ozon_api", "raw": item},
        )

    @staticmethod
    def _review(item: JsonObject) -> InboundEvent:
        external_id = OzonInboxGateway._required_string(item, "id", "review_id")
        text = OzonInboxGateway._review_text(item)
        product_id = OzonInboxGateway._optional_string(item, "sku", "product_id")
        rating_value = item.get("rating")
        rating = rating_value if isinstance(rating_value, int) else None
        return InboundEvent(
            marketplace=Marketplace.OZON,
            external_id=external_id,
            kind=MessageKind.REVIEW,
            text=text,
            rating=rating,
            product_id=product_id,
            metadata={"source": "ozon_api", "raw": item},
        )

    @staticmethod
    def _required_string(item: JsonObject, *keys: str) -> str:
        value = OzonInboxGateway._optional_string(item, *keys)
        if value is None:
            raise OzonProtocolError(f"Ozon item is missing required field: {'/'.join(keys)}")
        return value

    @staticmethod
    def _optional_string(item: JsonObject, *keys: str) -> str | None:
        for key in keys:
            value = item.get(key)
            if value is not None and str(value).strip():
                return str(value)
        return None

    @staticmethod
    def _review_text(item: JsonObject) -> str:
        parts = [
            OzonInboxGateway._optional_string(item, "text", "content"),
            OzonInboxGateway._optional_string(item, "positive", "pros"),
            OzonInboxGateway._optional_string(item, "negative", "cons"),
        ]
        text = "\n".join(part for part in parts if part)
        return text or "[Отзыв без текста]"


def client_from_settings(settings: Settings) -> OzonClient:
    return OzonClient(
        base_url=settings.ozon_base_url,
        client_id=settings.ozon_client_id,
        question_read_key=settings.ozon_question_read_api_key,
        review_read_key=settings.ozon_review_read_api_key,
        product_read_key=settings.ozon_product_read_api_key,
        question_write_key=settings.ozon_question_write_api_key,
        review_write_key=settings.ozon_review_write_api_key,
        write_enabled=settings.ozon_write_enabled,
        retry_attempts=settings.ozon_retry_attempts,
        retry_backoff_seconds=settings.ozon_retry_backoff_seconds,
    )
