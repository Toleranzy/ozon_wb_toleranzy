from __future__ import annotations

import json
import re
from typing import Any

import httpx
from pydantic import SecretStr, ValidationError

from marketbot.domain.models import InboundEvent, PolicyDecision
from marketbot.drafting.base import (
    DraftGenerationError,
    GeneratedDraft,
    SourceCitation,
)


class AggregatorDraftGenerator:
    """OpenAI-compatible LLM transport with optional aggregator web plugin."""

    def __init__(
        self,
        *,
        api_key: SecretStr,
        model: str,
        base_url: str,
        web_search_enabled: bool = False,
        web_search_max_results: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._web_search_enabled = web_search_enabled
        self._web_search_max_results = web_search_max_results
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            transport=transport,
            timeout=httpx.Timeout(45.0),
        )

    async def generate(self, event: InboundEvent, decision: PolicyDecision) -> GeneratedDraft:
        needs_research = decision.scenario_id == "unknown"
        if needs_research and not self._web_search_enabled:
            raise DraftGenerationError("Web search is disabled for an unknown scenario")
        if not needs_research and not decision.draft_text:
            raise DraftGenerationError("A verified template is required without web search")

        response = await self._client.post(
            "/chat/completions",
            headers={
                "Authorization": f"Bearer {self._api_key.get_secret_value()}",
                "Content-Type": "application/json",
            },
            json=self._payload(event, decision, needs_research=needs_research),
        )
        if response.status_code >= 400:
            raise DraftGenerationError(
                f"LLM aggregator request failed with HTTP {response.status_code}"
            )
        try:
            data = response.json()
            message = data["choices"][0]["message"]
            content = message["content"]
            if not isinstance(content, str):
                raise TypeError
            parsed = json.loads(self._strip_fence(content))
            draft = GeneratedDraft.model_validate(parsed)
            annotation_sources = self._annotation_sources(message.get("annotations"))
            if annotation_sources:
                draft = draft.model_copy(update={"sources": annotation_sources})
        except (KeyError, IndexError, TypeError, ValueError, ValidationError) as exc:
            raise DraftGenerationError(
                "LLM aggregator returned an invalid structured response"
            ) from exc
        if needs_research and not draft.sources:
            raise DraftGenerationError("Web research returned no verifiable sources")
        if needs_research:
            draft = draft.model_copy(update={"needs_operator": True})
        return draft

    async def close(self) -> None:
        await self._client.aclose()

    def _payload(
        self,
        event: InboundEvent,
        decision: PolicyDecision,
        *,
        needs_research: bool,
    ) -> dict[str, Any]:
        if needs_research:
            task = (
                "Найди только проверяемую информацию, необходимую для ответа. "
                "Не используй форумы и пользовательские отзывы как источник характеристик. "
                "Не выдумывай совместимость, гарантию, наличие, цену или условия возврата. "
                "Если надёжных данных нет, прямо попроси оператора уточнить информацию. "
                "Верни минимум один источник в sources. needs_operator всегда true."
            )
        else:
            task = (
                "Используй факты исключительно из verified_template. Не добавляй сведения "
                "из общих знаний. Если данных недостаточно, needs_operator=true."
            )
        schema = {
            "text": "черновик ответа покупателю",
            "confidence": "число от 0 до 1",
            "needs_operator": True,
            "rationale": "краткое объяснение",
            "sources": [{"title": "название источника", "url": "https://..."}],
        }
        context = {
            "marketplace": event.marketplace.value,
            "kind": event.kind.value,
            "customer_text": event.text,
            "rating": event.rating,
            "product_category": event.product_category,
            "product_id": event.product_id,
            "verified_template": decision.draft_text,
            "task": task,
            "output_schema": schema,
        }
        payload: dict[str, Any] = {
            "model": self._model,
            "temperature": 0.1,
            "max_tokens": 800,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Ты готовишь безопасный черновик ответа покупателю маркетплейса. "
                        "Не обещай компенсацию и не проси изменить отзыв. Ответь только JSON."
                    ),
                },
                {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
            ],
        }
        if needs_research:
            payload["plugins"] = [{"id": "web", "max_results": self._web_search_max_results}]
        return payload

    @staticmethod
    def _strip_fence(content: str) -> str:
        match = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", content, re.DOTALL)
        return match.group(1) if match else content

    @staticmethod
    def _annotation_sources(raw: object) -> list[SourceCitation]:
        if not isinstance(raw, list):
            return []
        sources: list[SourceCitation] = []
        seen: set[str] = set()
        for item in raw:
            if not isinstance(item, dict):
                continue
            citation = item.get("url_citation")
            if not isinstance(citation, dict):
                continue
            url = citation.get("url")
            title = citation.get("title") or url
            if isinstance(url, str) and isinstance(title, str) and url not in seen:
                try:
                    sources.append(SourceCitation(title=title, url=url))
                except ValidationError:
                    continue
                seen.add(url)
        return sources[:5]
