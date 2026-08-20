from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from marketbot.db.models import TelegramEditSessionRecord


class TelegramEditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, chat_id: str) -> TelegramEditSessionRecord | None:
        return await self.session.get(TelegramEditSessionRecord, chat_id)

    async def start(self, chat_id: str, message_id: str, expires_at_epoch: int) -> None:
        existing = await self.get(chat_id)
        if existing is None:
            self.session.add(
                TelegramEditSessionRecord(
                    chat_id=chat_id,
                    message_id=message_id,
                    expires_at_epoch=expires_at_epoch,
                )
            )
        else:
            existing.message_id = message_id
            existing.expires_at_epoch = expires_at_epoch
        await self.session.flush()

    async def finish(self, record: TelegramEditSessionRecord) -> None:
        await self.session.delete(record)
        await self.session.flush()
