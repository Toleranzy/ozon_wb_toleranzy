from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from marketbot.db.models import AuditRecord, MessageRecord
from marketbot.domain.models import InboundEvent, MessageStatus, PolicyDecision


class MessageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def ingest(self, event: InboundEvent) -> tuple[MessageRecord, bool]:
        record = MessageRecord(
            marketplace=event.marketplace.value,
            external_id=event.external_id,
            kind=event.kind.value,
            text=event.text,
            rating=event.rating,
            product_category=event.product_category,
            product_id=event.product_id,
            source_metadata=event.metadata,
            status=MessageStatus.RECEIVED.value,
        )
        self.session.add(record)
        try:
            await self.session.flush()
        except IntegrityError:
            await self.session.rollback()
            existing = await self.get_by_external(event.marketplace.value, event.external_id)
            if existing is None:
                raise
            return existing, False

        await self.add_audit(record.id, "message_received", {"external_id": event.external_id})
        return record, True

    async def get_by_external(self, marketplace: str, external_id: str) -> MessageRecord | None:
        result = await self.session.execute(
            select(MessageRecord).where(
                MessageRecord.marketplace == marketplace,
                MessageRecord.external_id == external_id,
            )
        )
        return result.scalar_one_or_none()

    async def get(self, message_id: str) -> MessageRecord | None:
        return await self.session.get(MessageRecord, message_id)

    async def list(self, *, limit: int = 100) -> list[MessageRecord]:
        result = await self.session.execute(
            select(MessageRecord).order_by(MessageRecord.created_at.desc()).limit(limit)
        )
        return list(result.scalars())

    async def apply_decision(
        self,
        record: MessageRecord,
        decision: PolicyDecision,
        status: MessageStatus,
    ) -> None:
        record.scenario_id = decision.scenario_id
        record.route_action = decision.action.value
        record.risk = decision.risk.value
        record.decision_reason = decision.reason
        record.draft_text = decision.draft_text
        record.status = status.value
        await self.add_audit(
            record.id,
            "policy_decision",
            {
                "scenario_id": decision.scenario_id,
                "action": decision.action.value,
                "risk": decision.risk.value,
                "status": status.value,
            },
        )
        await self.session.flush()

    async def set_status(
        self,
        record: MessageRecord,
        status: MessageStatus,
        *,
        event_type: str,
        payload: dict[str, object] | None = None,
    ) -> None:
        record.status = status.value
        await self.add_audit(record.id, event_type, payload or {})
        await self.session.flush()

    async def mark_published(self, record: MessageRecord, publication_id: str, text: str) -> None:
        record.status = MessageStatus.PUBLISHED.value
        record.final_text = text
        record.publication_id = publication_id
        record.published_at = datetime.now(UTC)
        await self.add_audit(
            record.id,
            "message_published",
            {"publication_id": publication_id},
        )
        await self.session.flush()

    async def add_audit(self, message_id: str, event_type: str, payload: dict[str, object]) -> None:
        self.session.add(AuditRecord(message_id=message_id, event_type=event_type, payload=payload))
