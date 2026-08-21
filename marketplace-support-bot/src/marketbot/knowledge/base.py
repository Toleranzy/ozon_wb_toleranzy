from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from marketbot.domain.models import InboundEvent, Marketplace, MessageKind, RiskLevel, RouteAction

TOKEN_RE = re.compile(r"[a-zа-я0-9]+", re.IGNORECASE)


def normalize(text: str) -> str:
    return " ".join(TOKEN_RE.findall(text.lower().replace("ё", "е")))


class KnowledgeEntry(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9_]+$")
    marketplaces: list[Marketplace] = Field(default_factory=list)
    kinds: list[MessageKind] = Field(default_factory=list)
    product_categories: list[str] = Field(default_factory=list)
    triggers: list[str] = Field(min_length=1)
    answers: list[str] = Field(default_factory=list)
    action: RouteAction = RouteAction.REQUIRE_APPROVAL
    risk: RiskLevel = RiskLevel.MEDIUM
    missing_fields: list[str] = Field(default_factory=list)
    enabled: bool = True
    source: str = "client_methodology"
    operator_note: str | None = None

    def choose_answer(self, seed: str) -> str | None:
        if not self.answers:
            return None
        digest = hashlib.sha256(f"{self.id}:{seed}".encode()).digest()
        return self.answers[int.from_bytes(digest[:4]) % len(self.answers)]


@dataclass(frozen=True, slots=True)
class KnowledgeMatch:
    entry: KnowledgeEntry
    score: float


class KnowledgeBase:
    def __init__(self, entries: list[KnowledgeEntry]) -> None:
        self.entries = entries

    @classmethod
    def load(cls, path: Path) -> KnowledgeBase:
        with path.open(encoding="utf-8") as source:
            raw = yaml.safe_load(source) or []
        if not isinstance(raw, list):
            raise ValueError("Knowledge base root must be a list")
        return cls([KnowledgeEntry.model_validate(item) for item in raw])

    @classmethod
    def default(cls) -> KnowledgeBase:
        resource = files("marketbot.knowledge").joinpath("answer_templates.yaml")
        with resource.open(encoding="utf-8") as source:
            raw = yaml.safe_load(source) or []
        if not isinstance(raw, list):
            raise ValueError("Knowledge base root must be a list")
        return cls([KnowledgeEntry.model_validate(item) for item in raw])

    def search(self, event: InboundEvent) -> KnowledgeMatch | None:
        query = normalize(event.text)
        query_tokens = set(query.split())
        best: KnowledgeMatch | None = None
        for entry in self.entries:
            if not self._eligible(entry, event):
                continue
            score = max(
                self._trigger_score(query, query_tokens, trigger) for trigger in entry.triggers
            )
            if event.product_category and event.product_category in entry.product_categories:
                score = min(1.0, score + 0.08)
            if best is None or score > best.score:
                best = KnowledgeMatch(entry, score)
        return best

    @staticmethod
    def _eligible(entry: KnowledgeEntry, event: InboundEvent) -> bool:
        if not entry.enabled:
            return False
        if entry.marketplaces and event.marketplace not in entry.marketplaces:
            return False
        if entry.kinds and event.kind not in entry.kinds:
            return False
        if (
            entry.product_categories
            and event.product_category
            and event.product_category not in entry.product_categories
        ):
            return False
        return True

    @staticmethod
    def _trigger_score(query: str, query_tokens: set[str], trigger: str) -> float:
        normalized_trigger = normalize(trigger)
        if normalized_trigger in query:
            return 1.0
        trigger_tokens = set(normalized_trigger.split())
        if not trigger_tokens or not query_tokens:
            return 0.0
        overlap = len(query_tokens & trigger_tokens)
        coverage = overlap / min(len(query_tokens), len(trigger_tokens))
        jaccard = overlap / len(query_tokens | trigger_tokens)
        return 0.7 * coverage + 0.3 * jaccard
