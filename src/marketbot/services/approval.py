from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from marketbot.connectors.base import MarketplaceGateway
from marketbot.db.repository import MessageRepository
from marketbot.domain.models import (
    Marketplace,
    MessageKind,
    MessageStatus,
    PublicationRequest,
    PublicationResult,
)
from marketbot.policies.guardrails import OutputGuardrails


class ApprovalError(RuntimeError):
    pass


class MessageNotFoundError(ApprovalError):
    pass


class InvalidMessageStateError(ApprovalError):
    pass


class PublishingDisabledError(ApprovalError):
    pass


class ApprovalService:
    def __init__(
        self,
        session: AsyncSession,
        gateway: MarketplaceGateway,
        *,
        publish_mode: str,
        guardrails: OutputGuardrails | None = None,
    ) -> None:
        self.session = session
        self.gateway = gateway
        self.publish_mode = publish_mode
        self.guardrails = guardrails or OutputGuardrails()
        self.repository = MessageRepository(session)

    async def approve(
        self, message_id: str, *, edited_text: str | None = None
    ) -> PublicationResult:
        if self.publish_mode == "disabled":
            raise PublishingDisabledError("Publishing is disabled")

        record = await self.repository.get(message_id)
        if record is None:
            raise MessageNotFoundError(message_id)
        if self.publish_mode == "ozon" and record.marketplace != Marketplace.OZON.value:
            raise ApprovalError("Ozon publish mode cannot publish another marketplace")
        if (
            self.publish_mode == "wildberries"
            and record.marketplace != Marketplace.WILDBERRIES.value
        ):
            raise ApprovalError("Wildberries publish mode cannot publish another marketplace")

        retryable = {MessageStatus.PENDING_APPROVAL.value}
        # The local mock accepts an idempotency key. Ozon's write endpoints do
        # not provide the same guarantee, so an ambiguous live failure must be
        # reconciled in the cabinet instead of being blindly retried.
        if self.publish_mode == "mock":
            retryable.update(
                {
                    MessageStatus.PUBLISHING.value,
                    MessageStatus.PUBLISH_FAILED.value,
                }
            )
        if record.status not in retryable:
            raise InvalidMessageStateError(
                f"Message {message_id} cannot be approved from state {record.status}"
            )

        text = edited_text or record.final_text or record.draft_text
        if not text:
            raise ApprovalError("Message has no draft to approve")

        check = self.guardrails.check(text)
        if not check.allowed:
            record.failure_reason = ", ".join(check.violations)
            await self.repository.set_status(
                record,
                MessageStatus.BLOCKED,
                event_type="approval_blocked",
                payload={"violations": list(check.violations)},
            )
            await self.session.commit()
            raise ApprovalError(f"Draft blocked by guardrails: {record.failure_reason}")

        record.final_text = text
        record.failure_reason = None
        await self.repository.set_status(
            record,
            MessageStatus.PUBLISHING,
            event_type="message_approved",
        )
        # Persist the intent before the external call. A retry reuses the same idempotency key.
        await self.session.commit()

        request = PublicationRequest(
            marketplace=Marketplace(record.marketplace),
            external_id=record.external_id,
            kind=MessageKind(record.kind),
            text=text,
            idempotency_key=f"{record.marketplace}:{record.external_id}",
        )
        try:
            result = await self.gateway.publish(request)
        except Exception as exc:
            record.failure_reason = str(exc)
            await self.repository.set_status(
                record,
                MessageStatus.PUBLISH_FAILED,
                event_type="publication_failed",
                payload={"error": str(exc)},
            )
            await self.session.commit()
            raise

        await self.repository.mark_published(record, result.publication_id, text)
        await self.session.commit()
        return result

    async def reject(self, message_id: str) -> None:
        record = await self.repository.get(message_id)
        if record is None:
            raise MessageNotFoundError(message_id)
        if record.status != MessageStatus.PENDING_APPROVAL.value:
            raise InvalidMessageStateError(
                f"Message {message_id} cannot be rejected from state {record.status}"
            )
        await self.repository.set_status(
            record,
            MessageStatus.REJECTED,
            event_type="message_rejected",
        )
        await self.session.commit()
