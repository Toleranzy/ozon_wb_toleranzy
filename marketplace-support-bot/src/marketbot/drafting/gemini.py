from __future__ import annotations

import json
from typing import Any

import httpx
from pydantic import SecretStr, ValidationError

from marketbot.domain.models import InboundEvent, PolicyDecision
from marketbot.drafting.base import DraftGenerationError, GeneratedDraft


class GeminiDraftGenerator:
    def __init__(
        self,
        *,
        api_key: SecretStr,
        model: str = "gemini-2.5-flash-lite",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            transport=transport,
            timeout=httpx.Timeout(20.0),
        )

    async def generate(self, event: InboundEvent, decision: PolicyDecision) -> GeneratedDraft:
        if not decision.draft_text:
            raise DraftGenerationError(
                "A verified template draft is required before LLM generation"
            )
        response = await self._client.post(
            f"/models/{self._model}:generateContent",
            headers={
                "x-goog-api-key": self._api_key.get_secret_value(),
                "Content-Type": "application/json",
            },
            json=self._payload(event, decision),
        )
        if response.status_code >= 400:
            raise DraftGenerationError(f"Gemini request failed with HTTP {response.status_code}")
        try:
            data = response.json()
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(text)
            return GeneratedDraft.model_validate(parsed)
        except (KeyError, IndexError, TypeError, ValueError, ValidationError) as exc:
            raise DraftGenerationError("Gemini returned an invalid structured response") from exc

    async def close(self) -> None:
        await self._client.aclose()

    @staticmethod
    def _payload(event: InboundEvent, decision: PolicyDecision) -> dict[str, Any]:
        instruction = (
            "Ты готовишь только черновик ответа покупателю маркетплейса. "
            "Используй факты исключительно из проверенного шаблона ниже. "
            "Не обещай возврат, компенсацию, скидку, совместимость или характеристики, "
            "которых нет в шаблоне. Не проси удалить или изменить отзыв. "
            "Если данных недостаточно, needs_operator=true. Ответь только JSON."
        )
        context = {
            "marketplace": event.marketplace.value,
            "kind": event.kind.value,
            "customer_text": event.text,
            "rating": event.rating,
            "product_category": event.product_category,
            "verified_template": decision.draft_text,
            "policy_reason": decision.reason,
        }
        return {
            "systemInstruction": {"parts": [{"text": instruction}]},
            "contents": [
                {"role": "user", "parts": [{"text": json.dumps(context, ensure_ascii=False)}]}
            ],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": 600,
                "responseMimeType": "application/json",
                "responseJsonSchema": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                        "needs_operator": {"type": "boolean"},
                        "rationale": {"type": "string"},
                    },
                    "required": ["text", "confidence", "needs_operator", "rationale"],
                    "additionalProperties": False,
                },
            },
        }
