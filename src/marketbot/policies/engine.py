from __future__ import annotations

import re

from marketbot.domain.models import (
    InboundEvent,
    MessageKind,
    PolicyDecision,
    RiskLevel,
    RouteAction,
)
from marketbot.knowledge import KnowledgeBase


def _normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("ё", "е")).strip()


class PolicyEngine:
    """Rules that must win over any future LLM decision."""

    def __init__(self, knowledge_base: KnowledgeBase | None = None) -> None:
        self.knowledge_base = knowledge_base or KnowledgeBase.default()

    def decide(self, event: InboundEvent) -> PolicyDecision:
        text = _normalized(event.text)

        if self._is_review_manipulation(text):
            return PolicyDecision(
                scenario_id="review_manipulation",
                action=RouteAction.BLOCK,
                risk=RiskLevel.CRITICAL,
                reason="Обсуждение возврата или компенсации в обмен на изменение отзыва.",
            )

        if "оригинал" in text or "оригинальный" in text:
            return PolicyDecision(
                scenario_id="original_product",
                action=RouteAction.ESCALATE_TO_OPERATOR,
                risk=RiskLevel.HIGH,
                reason="Методичка явно требует передачи вопроса об оригинальности оператору.",
            )

        if self._is_expired_warranty(text):
            return PolicyDecision(
                scenario_id="expired_warranty",
                action=RouteAction.ESCALATE_TO_OPERATOR,
                risk=RiskLevel.HIGH,
                reason="В утверждённой базе пока нет политики для истёкшей гарантии.",
            )

        if self._is_compatibility_question(text):
            if event.product_category == "power_supply":
                return PolicyDecision(
                    scenario_id="power_supply_compatibility_missing_specs",
                    action=RouteAction.ASK_CLARIFICATION,
                    risk=RiskLevel.MEDIUM,
                    reason="Для проверки блока питания недостаточно технических параметров.",
                    draft_text=(
                        "Здравствуйте! Уточните, пожалуйста, точную модель устройства, "
                        "напряжение (V), силу тока (A), размер штекера и полярность старого "
                        "блока питания. После этого сможем проверить совместимость."
                    ),
                    missing_fields=[
                        "device_model",
                        "voltage",
                        "amperage",
                        "connector_size",
                        "polarity",
                    ],
                )
            return PolicyDecision(
                scenario_id="compatibility_requires_review",
                action=RouteAction.REQUIRE_APPROVAL,
                risk=RiskLevel.MEDIUM,
                reason="Совместимость нельзя подтверждать без проверенных данных о товаре.",
                draft_text=(
                    "Здравствуйте! Уточните, пожалуйста, точную модель устройства. "
                    "Мы проверим характеристики и подготовим ответ по совместимости."
                ),
                missing_fields=["device_model"],
            )

        if event.kind is MessageKind.REVIEW and event.rating == 5:
            product = (
                "оперативная память"
                if event.product_category == "ram"
                else "зарядное устройство"
                if event.product_category == "power_supply"
                else "товар"
            )
            return PolicyDecision(
                scenario_id="positive_five_star_review",
                action=RouteAction.REQUIRE_APPROVAL,
                risk=RiskLevel.LOW,
                reason="Безопасный позитивный отзыв; на первом этапе всё равно нужен оператор.",
                draft_text=(
                    f"Спасибо за отзыв и высокую оценку! Мы рады, что {product} вам подошёл."
                ),
            )

        if event.kind is MessageKind.REVIEW and event.rating is not None and event.rating <= 3:
            return PolicyDecision(
                scenario_id="negative_review",
                action=RouteAction.REQUIRE_APPROVAL,
                risk=RiskLevel.HIGH,
                reason="Негативные отзывы требуют ручного подтверждения.",
                draft_text=(
                    "Спасибо за обратную связь. Нам жаль, что товар не оправдал ожиданий. "
                    "Мы проверим ситуацию и предложим корректный способ решения."
                ),
            )

        match = self.knowledge_base.search(event)
        if match is not None and match.score >= 0.62:
            entry = match.entry
            draft = entry.choose_answer(event.external_id)
            reason = entry.operator_note or (
                f"Найден утверждённый шаблон методички; уверенность поиска {match.score:.2f}."
            )
            return PolicyDecision(
                scenario_id=f"knowledge:{entry.id}",
                action=entry.action,
                risk=entry.risk,
                reason=reason,
                draft_text=draft,
                missing_fields=entry.missing_fields,
            )

        return PolicyDecision(
            scenario_id="unknown",
            action=RouteAction.ESCALATE_TO_OPERATOR,
            risk=RiskLevel.HIGH,
            reason="Сценарий отсутствует в утверждённой базе знаний.",
        )

    @staticmethod
    def _is_compatibility_question(text: str) -> bool:
        return any(token in text for token in ("подойдет", "подходит", "совместим"))

    @staticmethod
    def _is_expired_warranty(text: str) -> bool:
        return "гарант" in text and any(
            token in text for token in ("законч", "истек", "прошл", "3 месяц")
        )

    @staticmethod
    def _is_review_manipulation(text: str) -> bool:
        has_review_change = "отзыв" in text and any(
            token in text for token in ("удал", "измен", "исправ")
        )
        has_exchange = any(
            token in text for token in ("если", "в обмен", "за это", "тогда вернете", "компенсац")
        )
        return has_review_change and has_exchange
