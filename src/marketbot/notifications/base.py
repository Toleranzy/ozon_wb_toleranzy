from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from marketbot.domain.models import InboundEvent, MessageStatus, PolicyDecision


@dataclass(frozen=True, slots=True)
class OperatorNotification:
    message_id: str
    event: InboundEvent
    decision: PolicyDecision
    status: MessageStatus


class NotificationError(RuntimeError):
    pass


class OperatorNotifier(Protocol):
    async def notify(self, notification: OperatorNotification) -> None: ...

    async def close(self) -> None: ...


@dataclass(slots=True)
class FakeOperatorNotifier:
    notifications: list[OperatorNotification] = field(default_factory=list)

    async def notify(self, notification: OperatorNotification) -> None:
        self.notifications.append(notification)

    async def close(self) -> None:
        return None
