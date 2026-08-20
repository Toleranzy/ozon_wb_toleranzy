from __future__ import annotations

from collections.abc import Awaitable, Callable

import httpx
import pytest
from pydantic import SecretStr

from marketbot.connectors.wildberries import (
    WildberriesAuthenticationError,
    WildberriesClient,
    WildberriesConfigurationError,
    WildberriesGateway,
    WildberriesPermissionError,
    WildberriesProtocolError,
    WildberriesWriteDisabledError,
)
from marketbot.domain.models import Marketplace, MessageKind, PublicationRequest
from marketbot.mock_api.wildberries import create_app


def make_client(
    transport: httpx.AsyncBaseTransport,
    *,
    read_token: str | None = "wb-read",
    write_token: str | None = "wb-write",
    write_enabled: bool = False,
    retries: int = 3,
    sleep: Callable[[float], Awaitable[None]] | None = None,
) -> WildberriesClient:
    async def no_sleep(_: float) -> None:
        return None

    return WildberriesClient(
        base_url="http://wb.mock",
        read_token=SecretStr(read_token) if read_token else None,
        write_token=SecretStr(write_token) if write_token else None,
        write_enabled=write_enabled,
        retry_attempts=retries,
        retry_backoff_seconds=0.01,
        transport=transport,
        sleep=sleep or no_sleep,
    )


@pytest.mark.asyncio
async def test_read_contract_headers_pagination_and_mapping() -> None:
    app = create_app()
    client = make_client(httpx.ASGITransport(app=app))
    gateway = WildberriesGateway(client, page_size=1)
    try:
        events = await gateway.fetch_events()
    finally:
        await gateway.close()

    assert [event.kind for event in events] == [MessageKind.QUESTION, MessageKind.REVIEW]
    assert events[0].marketplace is Marketplace.WILDBERRIES
    assert events[0].external_id == "wb-question-1"
    assert events[0].product_id == "14917842"
    assert events[1].rating == 4
    assert events[1].text == "Товар хороший\nУдобный\nКоробка помята"


@pytest.mark.asyncio
async def test_write_gate_and_official_payloads() -> None:
    app = create_app()
    disabled = WildberriesGateway(make_client(httpx.ASGITransport(app=app)))
    request = PublicationRequest(
        marketplace=Marketplace.WILDBERRIES,
        external_id="wb-question-1",
        kind=MessageKind.QUESTION,
        text="Подойдёт",
        idempotency_key="wildberries:wb-question-1",
    )
    try:
        with pytest.raises(WildberriesWriteDisabledError):
            await disabled.publish(request)
    finally:
        await disabled.close()

    enabled = WildberriesGateway(
        make_client(httpx.ASGITransport(app=app), write_enabled=True)
    )
    try:
        question = await enabled.publish(request)
        feedback = await enabled.publish(
            request.model_copy(
                update={"external_id": "wb-feedback-1", "kind": MessageKind.REVIEW}
            )
        )
    finally:
        await enabled.close()

    assert question.publication_id == "wb:question:wb-question-1"
    assert feedback.publication_id == "wb:review:wb-feedback-1"
    assert app.state.question_answers == [
        {"id": "wb-question-1", "text": "Подойдёт", "state": "wbRu"}
    ]
    assert app.state.feedback_answers == [{"id": "wb-feedback-1", "text": "Подойдёт"}]


@pytest.mark.asyncio
async def test_auth_permission_retry_and_safe_errors() -> None:
    statuses = iter([429, 503, 200])
    delays: list[float] = []

    async def handler(_: httpx.Request) -> httpx.Response:
        status = next(statuses)
        headers = {"Retry-After": "0.02"} if status == 429 else {}
        return httpx.Response(
            status,
            headers=headers,
            json={"data": {"questions": []}, "error": False},
        )

    async def record_sleep(delay: float) -> None:
        delays.append(delay)

    client = make_client(httpx.MockTransport(handler), sleep=record_sleep)
    try:
        page = await client.list_questions()
    finally:
        await client.close()
    assert page.items == []
    assert delays == [0.02, 0.02]

    for status, error in ((401, WildberriesAuthenticationError), (403, WildberriesPermissionError)):
        secret = "secret-wb-token"

        def fail(_: httpx.Request, code: int = status, body: str = secret) -> httpx.Response:
            return httpx.Response(code, text=body)

        failing = make_client(
            httpx.MockTransport(fail),
            read_token=secret,
            retries=1,
        )
        try:
            with pytest.raises(error) as caught:
                await failing.list_questions()
        finally:
            await failing.close()
        assert secret not in str(caught.value)


@pytest.mark.asyncio
async def test_configuration_and_protocol_errors() -> None:
    missing = make_client(httpx.MockTransport(lambda _: httpx.Response(200)), read_token=None)
    try:
        with pytest.raises(WildberriesConfigurationError):
            await missing.list_questions()
    finally:
        await missing.close()

    malformed = make_client(
        httpx.MockTransport(lambda _: httpx.Response(200, json={"unexpected": []}))
    )
    try:
        with pytest.raises(WildberriesProtocolError):
            await malformed.list_feedbacks()
    finally:
        await malformed.close()
