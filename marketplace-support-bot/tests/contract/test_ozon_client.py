from __future__ import annotations

import json
from collections.abc import Awaitable, Callable

import httpx
import pytest
from pydantic import SecretStr

from marketbot.connectors.ozon import (
    OzonAuthenticationError,
    OzonClient,
    OzonConfigurationError,
    OzonInboxGateway,
    OzonPermissionError,
    OzonProtocolError,
    OzonWriteDisabledError,
)
from marketbot.domain.models import Marketplace, MessageKind, PublicationRequest
from marketbot.mock_api.ozon import create_app


def make_client(
    transport: httpx.AsyncBaseTransport,
    *,
    client_id: str | None = "mock-client",
    write_enabled: bool = False,
    retries: int = 3,
    sleep: Callable[[float], Awaitable[None]] | None = None,
) -> OzonClient:
    async def no_sleep(_: float) -> None:
        return None

    sleep_fn = sleep if sleep is not None else no_sleep
    return OzonClient(
        base_url="http://ozon.mock",
        client_id=client_id,
        question_read_key=SecretStr("question-read"),
        review_read_key=SecretStr("review-read"),
        product_read_key=SecretStr("product-read"),
        question_write_key=SecretStr("question-write"),
        review_write_key=SecretStr("review-write"),
        write_enabled=write_enabled,
        retry_attempts=retries,
        retry_backoff_seconds=0.01,
        transport=transport,
        sleep=sleep_fn,
    )


@pytest.mark.asyncio
async def test_read_contracts_and_scoped_headers() -> None:
    app = create_app()
    client = make_client(httpx.ASGITransport(app=app))
    try:
        questions = await client.list_questions(limit=1)
        reviews = await client.list_reviews(limit=1)
        products = await client.list_products(limit=1)
    finally:
        await client.close()

    assert questions.items[0]["id"] == "ozon-question-1"
    assert questions.next_cursor == "question-next"
    assert reviews.items[0]["rating"] == 4
    assert reviews.next_cursor == "review-next"
    assert products.items[0]["offer_id"] == "SKU-501"
    assert products.next_cursor == "product-next"


@pytest.mark.asyncio
async def test_request_path_headers_and_body() -> None:
    captured: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"questions": [], "last_id": ""})

    client = make_client(httpx.MockTransport(handler))
    try:
        await client.list_questions(limit=17, last_id="cursor")
    finally:
        await client.close()

    request = captured[0]
    assert request.url.path == "/v1/question/list"
    assert request.headers["Client-Id"] == "mock-client"
    assert request.headers["Api-Key"] == "question-read"
    assert json.loads(request.content) == {
        "filter": {"status": "NEW"},
        "last_id": "cursor",
        "limit": 17,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "error"),
    [(401, OzonAuthenticationError), (403, OzonPermissionError)],
)
async def test_auth_errors_are_typed_and_do_not_leak_key(
    status: int, error: type[Exception]
) -> None:
    key = "top-secret-key"

    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text=f"server echoed {key}")

    client = OzonClient(
        base_url="http://ozon.mock",
        client_id="client",
        question_read_key=SecretStr(key),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(error) as caught:
            await client.list_questions()
    finally:
        await client.close()
    assert key not in str(caught.value)


@pytest.mark.asyncio
async def test_retries_rate_limit_and_server_error() -> None:
    statuses = iter([429, 503, 200])
    delays: list[float] = []

    async def handler(_: httpx.Request) -> httpx.Response:
        status = next(statuses)
        headers = {"Retry-After": "0.02"} if status == 429 else {}
        return httpx.Response(status, headers=headers, json={"questions": []})

    async def record_sleep(delay: float) -> None:
        delays.append(delay)

    client = make_client(httpx.MockTransport(handler), sleep=record_sleep)
    try:
        page = await client.list_questions()
    finally:
        await client.close()
    assert page.items == []
    assert delays == [0.02, 0.02]


@pytest.mark.asyncio
async def test_write_requires_flag_and_correct_scoped_key() -> None:
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    disabled = make_client(transport)
    try:
        with pytest.raises(OzonWriteDisabledError):
            await disabled.create_question_answer(question_id="q1", text="Ответ")
    finally:
        await disabled.close()

    enabled = make_client(httpx.ASGITransport(app=app), write_enabled=True)
    try:
        answer = await enabled.create_question_answer(question_id="q1", text="Ответ", sku=10)
        comment = await enabled.create_review_comment(review_id="r1", text="Спасибо")
    finally:
        await enabled.close()
    assert answer["result"]["answer_id"] == "answer-1"
    assert comment["result"]["comment_id"] == "comment-1"


@pytest.mark.asyncio
async def test_configuration_and_protocol_errors() -> None:
    missing = make_client(httpx.MockTransport(lambda _: httpx.Response(200)), client_id=None)
    try:
        with pytest.raises(OzonConfigurationError):
            await missing.list_questions()
    finally:
        await missing.close()

    malformed = make_client(
        httpx.MockTransport(lambda _: httpx.Response(200, json={"unexpected": []}))
    )
    try:
        with pytest.raises(OzonProtocolError):
            await malformed.list_questions()
    finally:
        await malformed.close()


@pytest.mark.asyncio
async def test_gateway_maps_questions_and_reviews() -> None:
    client = make_client(httpx.ASGITransport(app=create_app()))
    gateway = OzonInboxGateway(client)
    try:
        events = await gateway.fetch_events()
    finally:
        await gateway.close()
    assert [event.kind for event in events] == [MessageKind.QUESTION, MessageKind.REVIEW]
    assert events[0].external_id == "ozon-question-1"
    assert events[0].product_id == "100001"
    assert events[1].rating == 4


@pytest.mark.asyncio
async def test_gateway_publishes_question_and_review_with_write_gate() -> None:
    app = create_app()
    gateway = OzonInboxGateway(
        make_client(httpx.ASGITransport(app=app), write_enabled=True)
    )
    try:
        question = await gateway.publish(
            PublicationRequest(
                marketplace=Marketplace.OZON,
                external_id="q-1",
                kind=MessageKind.QUESTION,
                text="Ответ на вопрос",
                idempotency_key="ozon:q-1",
            )
        )
        review = await gateway.publish(
            PublicationRequest(
                marketplace=Marketplace.OZON,
                external_id="r-1",
                kind=MessageKind.REVIEW,
                text="Ответ на отзыв",
                idempotency_key="ozon:r-1",
            )
        )
    finally:
        await gateway.close()

    assert question.publication_id == "answer-1"
    assert review.publication_id == "comment-1"
    assert app.state.question_answers[0]["question_id"] == "q-1"
    assert app.state.review_comments[0]["review_id"] == "r-1"
