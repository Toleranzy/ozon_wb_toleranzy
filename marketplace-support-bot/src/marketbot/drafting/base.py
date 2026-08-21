from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, Field

from marketbot.domain.models import InboundEvent, PolicyDecision


class GeneratedDraft(BaseModel):
    text: str = Field(min_length=1, max_length=5_000)
    confidence: float = Field(ge=0, le=1)
    needs_operator: bool = True
    rationale: str = Field(min_length=1, max_length=1_000)


class DraftGenerationError(RuntimeError):
    pass


class DraftGenerator(Protocol):
    async def generate(self, event: InboundEvent, decision: PolicyDecision) -> GeneratedDraft: ...

    async def close(self) -> None: ...
