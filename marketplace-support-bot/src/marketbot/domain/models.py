from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class Marketplace(StrEnum):
    OZON = "ozon"
    WILDBERRIES = "wildberries"


class MessageKind(StrEnum):
    QUESTION = "question"
    REVIEW = "review"


class RouteAction(StrEnum):
    AUTO_PUBLISH = "AUTO_PUBLISH"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
    ASK_CLARIFICATION = "ASK_CLARIFICATION"
    ESCALATE_TO_OPERATOR = "ESCALATE_TO_OPERATOR"
    BLOCK = "BLOCK"


class MessageStatus(StrEnum):
    RECEIVED = "RECEIVED"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    ESCALATED = "ESCALATED"
    BLOCKED = "BLOCKED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    PUBLISHING = "PUBLISHING"
    PUBLISHED = "PUBLISHED"
    PUBLISH_FAILED = "PUBLISH_FAILED"


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class InboundEvent(BaseModel):
    marketplace: Marketplace
    external_id: str = Field(min_length=1, max_length=200)
    kind: MessageKind
    text: str = Field(min_length=1, max_length=10_000)
    rating: int | None = Field(default=None, ge=1, le=5)
    product_category: str | None = Field(default=None, max_length=100)
    product_id: str | None = Field(default=None, max_length=200)
    metadata: dict[str, Any] = Field(default_factory=dict)


class PolicyDecision(BaseModel):
    scenario_id: str
    action: RouteAction
    risk: RiskLevel
    reason: str
    draft_text: str | None = None
    missing_fields: list[str] = Field(default_factory=list)


class PublicationRequest(BaseModel):
    marketplace: Marketplace
    external_id: str
    kind: MessageKind
    text: str = Field(min_length=1, max_length=5_000)
    idempotency_key: str = Field(min_length=1, max_length=500)


class PublicationResult(BaseModel):
    publication_id: str
    duplicate: bool = False
