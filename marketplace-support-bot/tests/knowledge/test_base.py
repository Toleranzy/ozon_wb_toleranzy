from __future__ import annotations

from marketbot.domain.models import InboundEvent, Marketplace, MessageKind, RouteAction
from marketbot.knowledge import KnowledgeBase
from marketbot.policies.engine import PolicyEngine


def event(text: str, *, marketplace: Marketplace = Marketplace.OZON) -> InboundEvent:
    return InboundEvent(
        marketplace=marketplace,
        external_id="kb-test",
        kind=MessageKind.QUESTION,
        text=text,
    )


def test_ozon_return_uses_marketplace_specific_template() -> None:
    match = KnowledgeBase.default().search(event("Подскажите, как оформить возврат?"))
    assert match is not None
    assert match.entry.id == "ozon_return_instructions"
    assert match.score >= 0.62


def test_wildberries_return_does_not_use_ozon_instructions() -> None:
    match = KnowledgeBase.default().search(
        event("Как оформить возврат?", marketplace=Marketplace.WILDBERRIES)
    )
    assert match is not None
    assert match.entry.id == "wb_return_instructions"


def test_quarantined_manipulation_is_never_retrieved() -> None:
    match = KnowledgeBase.default().search(event("Удалите отзыв и одобрим возврат"))
    assert match is None or not match.entry.id.startswith("quarantined_")


def test_policy_uses_curated_template_but_keeps_human_approval() -> None:
    decision = PolicyEngine().decide(event("Как оформить возврат на Озоне?"))
    assert decision.scenario_id == "knowledge:ozon_return_instructions"
    assert decision.action is RouteAction.REQUIRE_APPROVAL
    assert decision.draft_text is not None
    assert "личный кабинет Ozon" in decision.draft_text


def test_answer_rotation_is_deterministic() -> None:
    entry = next(
        item for item in KnowledgeBase.default().entries if item.id == "positive_ram_review"
    )
    assert entry.choose_answer("same-event") == entry.choose_answer("same-event")
