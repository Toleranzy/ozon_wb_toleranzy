from __future__ import annotations

import json

import httpx
import pytest
from pydantic import SecretStr

from marketbot.domain.models import (
    InboundEvent,
    Marketplace,
    MessageKind,
    PolicyDecision,
    RiskLevel,
    RouteAction,
)
from marketbot.drafting.base import DraftGenerationError
from marketbot.drafting.gemini import GeminiDraftGenerator


def sample_event() -> InboundEvent:
    return InboundEvent(
        marketplace=Marketplace.OZON,
        external_id="draft-1",
        kind=MessageKind.QUESTION,
        text="Как вернуть товар?",
    )


def sample_decision(*, draft: str | None = "Верните товар через личный кабинет.") -> PolicyDecision:
    return PolicyDecision(
        scenario_id="knowledge:return",
        action=RouteAction.REQUIRE_APPROVAL,
        risk=RiskLevel.HIGH,
        reason="Проверенный шаблон",
        draft_text=draft,
    )


@pytest.mark.asyncio
async def test_gemini_uses_json_schema_and_parses_result() -> None:
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        result = {
            "text": "Оформите возврат через личный кабинет.",
            "confidence": 0.91,
            "needs_operator": False,
            "rationale": "Использован утверждённый шаблон.",
        }
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": json.dumps(result)}]}}]},
        )

    generator = GeminiDraftGenerator(
        api_key=SecretStr("gemini-secret"),
        transport=httpx.MockTransport(handler),
    )
    try:
        result = await generator.generate(sample_event(), sample_decision())
    finally:
        await generator.close()

    assert result.confidence == 0.91
    payload = json.loads(requests[0].content)
    assert payload["generationConfig"]["responseMimeType"] == "application/json"
    assert payload["generationConfig"]["temperature"] == 0.1
    assert requests[0].headers["x-goog-api-key"] == "gemini-secret"


@pytest.mark.asyncio
async def test_gemini_fails_closed_without_verified_template() -> None:
    generator = GeminiDraftGenerator(
        api_key=SecretStr("secret"),
        transport=httpx.MockTransport(lambda _: httpx.Response(200)),
    )
    try:
        with pytest.raises(DraftGenerationError):
            await generator.generate(sample_event(), sample_decision(draft=None))
    finally:
        await generator.close()


@pytest.mark.asyncio
async def test_gemini_error_does_not_expose_response_or_key() -> None:
    key = "never-leak-this"
    generator = GeminiDraftGenerator(
        api_key=SecretStr(key),
        transport=httpx.MockTransport(lambda _: httpx.Response(403, text=f"rejected secret={key}")),
    )
    try:
        with pytest.raises(DraftGenerationError) as caught:
            await generator.generate(sample_event(), sample_decision())
    finally:
        await generator.close()
    assert key not in str(caught.value)
