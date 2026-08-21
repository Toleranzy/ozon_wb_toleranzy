from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from marketbot.connectors.base import MarketplaceGateway
from marketbot.db.repository import MessageRepository
from marketbot.domain.models import (
    InboundEvent,
    MessageStatus,
    RiskLevel,
    RouteAction,
)
from marketbot.drafting.base import DraftGenerationError, DraftGenerator
from marketbot.notifications.base import OperatorNotification, OperatorNotifier
from marketbot.policies.engine import PolicyEngine
from marketbot.policies.guardrails import OutputGuardrails


@dataclass(frozen=True, slots=True)
class ProcessingSummary:
    fetched: int = 0
    created: int = 0
    duplicates: int = 0
    blocked: int = 0
    escalated: int = 0
    pending_approval: int = 0


class MessageProcessor:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        policy: PolicyEngine | None = None,
        guardrails: OutputGuardrails | None = None,
        draft_generator: DraftGenerator | None = None,
        notifier: OperatorNotifier | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.policy = policy or PolicyEngine()
        self.guardrails = guardrails or OutputGuardrails()
        self.draft_generator = draft_generator
        self.notifier = notifier

    async def process_event(self, event: InboundEvent) -> tuple[bool, MessageStatus | None]:
        async with self.session_factory() as session:
            repository = MessageRepository(session)
            record, created = await repository.ingest(event)
            if not created:
                return False, None

            decision = self.policy.decide(event)
            can_generate = decision.draft_text is not None or decision.scenario_id == "unknown"
            if self.draft_generator is not None and can_generate:
                try:
                    generated = await self.draft_generator.generate(event, decision)
                except DraftGenerationError:
                    decision = decision.model_copy(
                        update={
                            "reason": decision.reason
                            + " ИИ недоступен или вернул некорректный результат; "
                            "оставлен исходный шаблон."
                        }
                    )
                else:
                    sources = ""
                    if generated.sources:
                        sources = " Источники: " + "; ".join(
                            f"{source.title} — {source.url}" for source in generated.sources
                        )
                    if generated.needs_operator or generated.confidence < 0.75:
                        decision = decision.model_copy(
                            update={
                                "action": RouteAction.REQUIRE_APPROVAL,
                                "risk": RiskLevel.HIGH,
                                "reason": decision.reason
                                + " ИИ отметил необходимость проверки оператором: "
                                + generated.rationale
                                + sources,
                                "draft_text": generated.text,
                            }
                        )
                    else:
                        decision = decision.model_copy(
                            update={
                                "reason": decision.reason
                                + " ИИ-черновик сформирован по шаблону."
                                + sources,
                                "draft_text": generated.text,
                            }
                        )
            status = self._status_for(decision.action)
            if decision.scenario_id == "unknown" and not decision.draft_text:
                status = MessageStatus.ESCALATED

            if decision.draft_text:
                check = self.guardrails.check(decision.draft_text)
                if not check.allowed:
                    decision = decision.model_copy(
                        update={
                            "action": RouteAction.BLOCK,
                            "reason": "Черновик нарушил guardrails: " + ", ".join(check.violations),
                            "draft_text": None,
                        }
                    )
                    status = MessageStatus.BLOCKED

            await repository.apply_decision(record, decision, status)
            await session.commit()
            if self.notifier is not None:
                try:
                    await self.notifier.notify(
                        OperatorNotification(
                            message_id=record.id,
                            event=event,
                            decision=decision,
                            status=status,
                        )
                    )
                except Exception as exc:
                    await repository.add_audit(
                        record.id,
                        "operator_notification_failed",
                        {"error_type": type(exc).__name__},
                    )
                else:
                    await repository.add_audit(record.id, "operator_notification_sent", {})
                await session.commit()
            return True, status

    async def poll_once(self, gateway: MarketplaceGateway) -> ProcessingSummary:
        events = await gateway.fetch_events()
        counters = {
            "created": 0,
            "duplicates": 0,
            "blocked": 0,
            "escalated": 0,
            "pending_approval": 0,
        }
        for event in events:
            created, status = await self.process_event(event)
            if not created:
                counters["duplicates"] += 1
                continue
            counters["created"] += 1
            if status is MessageStatus.BLOCKED:
                counters["blocked"] += 1
            elif status is MessageStatus.ESCALATED:
                counters["escalated"] += 1
            elif status is MessageStatus.PENDING_APPROVAL:
                counters["pending_approval"] += 1

        return ProcessingSummary(fetched=len(events), **counters)

    @staticmethod
    def _status_for(action: RouteAction) -> MessageStatus:
        if action is RouteAction.BLOCK:
            return MessageStatus.BLOCKED
        if action is RouteAction.ESCALATE_TO_OPERATOR:
            return MessageStatus.ESCALATED
        return MessageStatus.PENDING_APPROVAL
