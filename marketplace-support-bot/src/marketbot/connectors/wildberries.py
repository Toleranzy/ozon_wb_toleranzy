from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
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
QueryParams = dict[str, str | int | float | bool | None]
Sleep = Callable[[float], Awaitable[None]]


class WildberriesError(RuntimeError):
    """Base diagnostic error that never contains token values."""


class WildberriesConfigurationError(WildberriesError):
    pass


class WildberriesAuthenticationError(WildberriesError):
    pass


class WildberriesPermissionError(WildberriesError):
    pass


class WildberriesRateLimitError(WildberriesError):
    pass


class WildberriesServerError(WildberriesError):
    pass


class WildberriesTransportError(WildberriesError):
    pass


class WildberriesProtocolError(WildberriesError):
    pass


class WildberriesWriteDisabledError(WildberriesError):
    pass


@dataclass(frozen=True, slots=True)
class WildberriesPage:
    items: list[JsonObject]
    next_skip: int | None


class WildberriesClient:
    def __init__(
        self,
        *,
        base_url: str,
        read_token: SecretStr | None = None,
        write_token: SecretStr | None = None,
        write_enabled: bool = False,
        retry_attempts: int = 3,
        retry_backoff_seconds: float = 0.35,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._read_token = read_token
        self._write_token = write_token
        self._write_enabled = write_enabled
        self._retry_attempts = retry_attempts
        self._retry_backoff_seconds = retry_backoff_seconds
        self._sleep = sleep
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            transport=transport,
            timeout=httpx.Timeout(10.0),
        )

    async def ping(self) -> None:
        await self._request("GET", "/ping", scope="read", expect_json=False)

    async def list_questions(self, *, take: int = 100, skip: int = 0) -> WildberriesPage:
        data = await self._request(
            "GET",
            "/api/v1/questions",
            scope="read",
            params={"isAnswered": "false", "take": take, "skip": skip, "order": "dateAsc"},
        )
        return self._page(data, "questions", take=take, skip=skip)

    async def list_feedbacks(self, *, take: int = 100, skip: int = 0) -> WildberriesPage:
        data = await self._request(
            "GET",
            "/api/v1/feedbacks",
            scope="read",
            params={"isAnswered": "false", "take": take, "skip": skip, "order": "dateAsc"},
        )
        return self._page(data, "feedbacks", take=take, skip=skip)

    async def answer_question(self, *, question_id: str, text: str) -> None:
        self._require_writes()
        await self._request(
            "PATCH",
            "/api/v1/questions",
            scope="write",
            json={"id": question_id, "text": text, "state": "wbRu"},
            expect_json=False,
        )

    async def answer_feedback(self, *, feedback_id: str, text: str) -> None:
        self._require_writes()
        await self._request(
            "POST",
            "/api/v1/feedbacks/answer",
            scope="write",
            json={"id": feedback_id, "text": text},
            expect_json=False,
        )

    async def close(self) -> None:
        await self._client.aclose()

    def _require_writes(self) -> None:
        if not self._write_enabled:
            raise WildberriesWriteDisabledError(
                "Wildberries writes are disabled by WB_WRITE_ENABLED"
            )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        scope: str,
        params: QueryParams | None = None,
        json: JsonObject | None = None,
        expect_json: bool = True,
    ) -> JsonObject:
        headers = self._headers(scope)
        for attempt in range(1, self._retry_attempts + 1):
            try:
                response = await self._client.request(
                    method, path, params=params, json=json, headers=headers
                )
            except httpx.TransportError as exc:
                if attempt == self._retry_attempts:
                    raise WildberriesTransportError("Wildberries API transport failure") from exc
                await self._sleep(self._backoff(attempt))
                continue
            if (response.status_code == 429 or response.status_code >= 500) and (
                attempt < self._retry_attempts
            ):
                await self._sleep(self._retry_delay(response, attempt))
                continue
            self._raise_for_status(response)
            if not expect_json or response.status_code == 204:
                return {}
            try:
                data = response.json()
            except ValueError as exc:
                raise WildberriesProtocolError("Wildberries API returned invalid JSON") from exc
            if not isinstance(data, dict):
                raise WildberriesProtocolError("Wildberries API returned a non-object response")
            if data.get("error") is True:
                raise WildberriesProtocolError("Wildberries API returned an application error")
            return data
        raise AssertionError("retry loop ended unexpectedly")

    def _headers(self, scope: str) -> dict[str, str]:
        token = self._read_token if scope == "read" else self._write_token
        if token is None or not token.get_secret_value():
            raise WildberriesConfigurationError(f"WB {scope} token is not configured")
        return {"Authorization": token.get_secret_value(), "Content-Type": "application/json"}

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
        error: type[WildberriesError]
        if status == 401:
            error = WildberriesAuthenticationError
        elif status == 403:
            error = WildberriesPermissionError
        elif status == 429:
            error = WildberriesRateLimitError
        elif status >= 500:
            error = WildberriesServerError
        else:
            error = WildberriesError
        raise error(f"Wildberries API request failed with HTTP {status}")

    @staticmethod
    def _page(data: JsonObject, key: str, *, take: int, skip: int) -> WildberriesPage:
        payload = data.get("data")
        if not isinstance(payload, dict):
            raise WildberriesProtocolError("Wildberries response has no data object")
        items = payload.get(key)
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise WildberriesProtocolError(f"Wildberries response has no valid {key} list")
        return WildberriesPage(items=items, next_skip=skip + take if len(items) == take else None)


class WildberriesGateway:
    def __init__(
        self, client: WildberriesClient, *, page_size: int = 100, max_pages: int = 100
    ) -> None:
        self._client = client
        self._page_size = page_size
        self._max_pages = max_pages

    async def fetch_events(self) -> list[InboundEvent]:
        questions, feedbacks = await asyncio.gather(
            self._collect(self._client.list_questions),
            self._collect(self._client.list_feedbacks),
        )
        return [self._question(item) for item in questions] + [
            self._feedback(item) for item in feedbacks
        ]

    async def publish(self, request: PublicationRequest) -> PublicationResult:
        if request.marketplace is not Marketplace.WILDBERRIES:
            raise WildberriesProtocolError("Wildberries gateway received another marketplace")
        if request.kind is MessageKind.QUESTION:
            await self._client.answer_question(question_id=request.external_id, text=request.text)
        else:
            await self._client.answer_feedback(feedback_id=request.external_id, text=request.text)
        # WB write endpoints do not return a publication ID (204/empty success).
        return PublicationResult(publication_id=f"wb:{request.kind.value}:{request.external_id}")

    async def close(self) -> None:
        await self._client.close()

    async def _collect(
        self, fetch_page: Callable[..., Awaitable[WildberriesPage]]
    ) -> list[JsonObject]:
        items: list[JsonObject] = []
        skip = 0
        for _ in range(self._max_pages):
            page = await fetch_page(take=self._page_size, skip=skip)
            items.extend(page.items)
            if page.next_skip is None:
                break
            skip = page.next_skip
        return items

    @staticmethod
    def _product(item: JsonObject) -> tuple[str | None, str | None]:
        details = item.get("productDetails")
        if not isinstance(details, dict):
            return None, None
        nm_id = details.get("nmId")
        name = details.get("productName")
        return (str(nm_id) if nm_id is not None else None, str(name) if name else None)

    @classmethod
    def _question(cls, item: JsonObject) -> InboundEvent:
        external_id = cls._required(item, "id")
        text = cls._required(item, "text")
        product_id, category = cls._product(item)
        return InboundEvent(
            marketplace=Marketplace.WILDBERRIES,
            external_id=external_id,
            kind=MessageKind.QUESTION,
            text=text,
            product_id=product_id,
            product_category=category,
            metadata={"source": "wildberries_api", "raw": item},
        )

    @classmethod
    def _feedback(cls, item: JsonObject) -> InboundEvent:
        external_id = cls._required(item, "id")
        parts = [item.get("text"), item.get("pros"), item.get("cons")]
        text = "\n".join(str(part) for part in parts if part) or "[Отзыв без текста]"
        rating_value = item.get("productValuation")
        rating = rating_value if isinstance(rating_value, int) and 1 <= rating_value <= 5 else None
        product_id, category = cls._product(item)
        return InboundEvent(
            marketplace=Marketplace.WILDBERRIES,
            external_id=external_id,
            kind=MessageKind.REVIEW,
            text=text,
            rating=rating,
            product_id=product_id,
            product_category=category,
            metadata={"source": "wildberries_api", "raw": item},
        )

    @staticmethod
    def _required(item: JsonObject, key: str) -> str:
        value = item.get(key)
        if value is None or not str(value).strip():
            raise WildberriesProtocolError(f"Wildberries item is missing {key}")
        return str(value)


def client_from_settings(settings: Settings) -> WildberriesClient:
    return WildberriesClient(
        base_url=settings.wb_base_url,
        read_token=settings.wb_read_api_token,
        write_token=settings.wb_write_api_token,
        write_enabled=settings.wb_write_enabled,
        retry_attempts=settings.wb_retry_attempts,
        retry_backoff_seconds=settings.wb_retry_backoff_seconds,
    )
