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
from marketbot.drafting.aggregator import AggregatorDraftGenerator
from marketbot.drafting.base import DraftGenerationError


def event() -> InboundEvent:
    return InboundEvent(
        marketplace=Marketplace.OZON,
        external_id="research-1",
        kind=MessageKind.QUESTION,
        text="Из какого материала сделан товар?",
        product_id="SKU-1",
    )


def decision(*, scenario: str = "unknown", draft: str | None = None) -> PolicyDecision:
    return PolicyDecision(
        scenario_id=scenario,
        action=RouteAction.ESCALATE_TO_OPERATOR,
        risk=RiskLevel.HIGH,
        reason="Нет данных",
        draft_text=draft,
    )


@pytest.mark.asyncio
async def test_aggregator_web_search_requires_and_parses_citations() -> None:
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        content = json.dumps(
            {
                "text": "Уточняем материал по данным производителя.",
                "confidence": 0.7,
                "needs_operator": False,
                "rationale": "Найден официальный источник.",
                "sources": [],
            }
        )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": content,
                            "annotations": [
                                {
                                    "type": "url_citation",
                                    "url_citation": {
                                        "title": "Производитель",
                                        "url": "https://manufacturer.example/product",
                                    },
                                }
                            ],
                        }
                    }
                ]
            },
        )

    generator = AggregatorDraftGenerator(
        api_key=SecretStr("aggregator-secret"),
        model="google/gemini-2.5-flash-lite",
        base_url="http://aggregator.mock/v1",
        web_search_enabled=True,
        transport=httpx.MockTransport(handler),
    )
    try:
        result = await generator.generate(event(), decision())
    finally:
        await generator.close()

    assert result.needs_operator is True
    assert result.sources[0].url == "https://manufacturer.example/product"
    payload = json.loads(requests[0].content)
    assert payload["plugins"] == [{"id": "web", "max_results": 3}]
    assert requests[0].headers["Authorization"] == "Bearer aggregator-secret"


@pytest.mark.asyncio
async def test_unknown_scenario_fails_closed_without_search_or_sources() -> None:
    disabled = AggregatorDraftGenerator(
        api_key=SecretStr("secret"),
        model="model",
        base_url="http://aggregator.mock/v1",
        web_search_enabled=False,
        transport=httpx.MockTransport(lambda _: httpx.Response(200)),
    )
    try:
        with pytest.raises(DraftGenerationError):
            await disabled.generate(event(), decision())
    finally:
        await disabled.close()

    no_sources = AggregatorDraftGenerator(
        api_key=SecretStr("secret"),
        model="model",
        base_url="http://aggregator.mock/v1",
        web_search_enabled=True,
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "text": "Ответ",
                                        "confidence": 0.5,
                                        "needs_operator": True,
                                        "rationale": "Нет источников",
                                        "sources": [],
                                    }
                                )
                            }
                        }
                    ]
                },
            )
        ),
    )
    try:
        with pytest.raises(DraftGenerationError, match="no verifiable sources"):
            await no_sources.generate(event(), decision())
    finally:
        await no_sources.close()


@pytest.mark.asyncio
async def test_template_generation_does_not_enable_web_plugin() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "text": "Ответ по методичке",
                                    "confidence": 0.9,
                                    "needs_operator": False,
                                    "rationale": "Шаблон",
                                    "sources": [],
                                }
                            )
                        }
                    }
                ]
            },
        )

    generator = AggregatorDraftGenerator(
        api_key=SecretStr("secret"),
        model="model",
        base_url="http://aggregator.mock/v1",
        web_search_enabled=True,
        transport=httpx.MockTransport(handler),
    )
    try:
        result = await generator.generate(
            event(), decision(scenario="knowledge:test", draft="Проверенный шаблон")
        )
    finally:
        await generator.close()
    assert result.text == "Ответ по методичке"
    assert "plugins" not in json.loads(requests[0].content)
