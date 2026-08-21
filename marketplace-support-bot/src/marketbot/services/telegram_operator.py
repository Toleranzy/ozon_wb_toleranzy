from __future__ import annotations

import time
from collections import Counter
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from marketbot.connectors.base import MarketplaceGateway
from marketbot.db.repository import MessageRepository
from marketbot.db.telegram_edits import TelegramEditRepository
from marketbot.domain.models import (
    InboundEvent,
    Marketplace,
    MessageKind,
    MessageStatus,
    PolicyDecision,
    RiskLevel,
    RouteAction,
)
from marketbot.notifications.base import OperatorNotification
from marketbot.notifications.telegram import TelegramOperatorNotifier
from marketbot.policies.guardrails import OutputGuardrails
from marketbot.services.approval import (
    ApprovalError,
    ApprovalService,
    InvalidMessageStateError,
    MessageNotFoundError,
    PublishingDisabledError,
)


class TelegramOperatorController:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        gateway: MarketplaceGateway,
        bot: TelegramOperatorNotifier,
        *,
        publish_mode: str,
        edit_timeout_seconds: int = 15 * 60,
        guardrails: OutputGuardrails | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._gateway = gateway
        self._bot = bot
        self._publish_mode = publish_mode
        self._edit_timeout_seconds = edit_timeout_seconds
        self._guardrails = guardrails or OutputGuardrails()

    async def poll_once(
        self, offset: int | None = None, *, long_poll_seconds: int = 25
    ) -> int | None:
        updates = await self._bot.get_updates(
            offset=offset,
            long_poll_seconds=long_poll_seconds,
        )
        next_offset = offset
        for update in updates:
            update_id = update.get("update_id")
            if isinstance(update_id, int):
                next_offset = update_id + 1
            await self.handle_update(update)
        return next_offset

    async def handle_update(self, update: dict[str, Any]) -> None:
        callback = update.get("callback_query")
        if isinstance(callback, dict):
            await self._handle_callback(callback)
            return
        message = update.get("message")
        if isinstance(message, dict):
            await self._handle_message(message)

    async def _handle_callback(self, callback: dict[str, Any]) -> None:
        callback_id = callback.get("id")
        data = callback.get("data")
        if not isinstance(callback_id, str) or not isinstance(data, str):
            return
        if self._extract_chat_id(callback.get("message")) != self._bot.chat_id:
            await self._bot.answer_callback(callback_id, "Доступ запрещён", show_alert=True)
            return
        action, separator, message_id = data.partition(":")
        if not separator or not message_id:
            await self._bot.answer_callback(callback_id, "Некорректная команда", show_alert=True)
            return
        if action == "edit":
            await self._start_edit(callback_id, message_id)
            return
        if action not in {"approve", "reject"}:
            await self._bot.answer_callback(callback_id, "Неизвестная команда", show_alert=True)
            return
        await self._apply_action(callback_id, action, message_id)

    async def _start_edit(self, callback_id: str, message_id: str) -> None:
        async with self._session_factory() as session:
            messages = MessageRepository(session)
            record = await messages.get(message_id)
            if record is None:
                response = "Обращение не найдено в базе"
            elif record.status != MessageStatus.PENDING_APPROVAL.value:
                response = "Обращение уже обработано; редактирование запрещено"
            else:
                edits = TelegramEditRepository(session)
                await edits.start(
                    self._bot.chat_id,
                    message_id,
                    int(time.time()) + self._edit_timeout_seconds,
                )
                await messages.add_audit(message_id, "draft_edit_started", {})
                await session.commit()
                response = (
                    "Отправьте новый текст ответа одним сообщением в течение 15 минут. "
                    "Для отмены отправьте /cancel"
                )
        await self._bot.answer_callback(callback_id, response, show_alert=True)

    async def _handle_message(self, message: dict[str, Any]) -> None:
        if self._extract_chat_id(message) != self._bot.chat_id:
            return
        text = message.get("text")
        if isinstance(text, str) and text.strip().lower() in {"/start", "/help"}:
            await self._bot.send_text(
                "Я отправляю черновики ответов на проверку. Используйте кнопки под "
                "карточкой: одобрить, отклонить или открыть для правки.\n"
                "/status — состояние очереди\n/cancel — отменить редактирование"
            )
            return
        if isinstance(text, str) and text.strip().lower() == "/status":
            await self._send_status()
            return
        async with self._session_factory() as session:
            edits = TelegramEditRepository(session)
            edit = await edits.get(self._bot.chat_id)
            if edit is None:
                if isinstance(text, str) and text.strip().lower() == "/cancel":
                    await self._bot.send_text("Активного редактирования нет.")
                return
            if not isinstance(text, str):
                await self._bot.send_text("Для редактирования отправьте текстовое сообщение.")
                return
            messages = MessageRepository(session)
            record = await messages.get(edit.message_id)
            if record is None:
                await edits.finish(edit)
                await session.commit()
                await self._bot.send_text("Обращение больше не существует.")
                return
            if edit.expires_at_epoch < int(time.time()):
                await edits.finish(edit)
                await messages.add_audit(record.id, "draft_edit_expired", {})
                await session.commit()
                await self._bot.send_text("Время редактирования истекло. Нажмите кнопку ещё раз.")
                return
            if text.strip().lower() == "/cancel":
                await edits.finish(edit)
                await messages.add_audit(record.id, "draft_edit_cancelled", {})
                await session.commit()
                await self._bot.send_text("Редактирование отменено.")
                return
            edited_text = text.strip()
            if not edited_text or len(edited_text) > 5_000:
                await self._bot.send_text("Текст должен содержать от 1 до 5000 символов.")
                return
            check = self._guardrails.check(edited_text)
            if not check.allowed:
                await messages.add_audit(
                    record.id,
                    "draft_edit_blocked",
                    {"violations": list(check.violations)},
                )
                await session.commit()
                await self._bot.send_text(
                    "Текст заблокирован правилами безопасности: " + ", ".join(check.violations)
                )
                return
            if record.status != MessageStatus.PENDING_APPROVAL.value:
                await edits.finish(edit)
                await session.commit()
                await self._bot.send_text("Обращение уже обработано; изменения не сохранены.")
                return

            record.draft_text = edited_text
            record.final_text = None
            await edits.finish(edit)
            await messages.add_audit(record.id, "draft_edited", {})
            await session.commit()
            notification = self._notification_from_record(record)

        await self._bot.send_text("Черновик сохранён. Проверьте обновлённую карточку.")
        await self._bot.notify(notification)

    async def _send_status(self) -> None:
        async with self._session_factory() as session:
            records = await MessageRepository(session).list(limit=500)
        counts = Counter(record.status for record in records)
        await self._bot.send_text(
            "Состояние очереди:\n"
            f"ожидают проверки: {counts[MessageStatus.PENDING_APPROVAL.value]}\n"
            f"эскалированы: {counts[MessageStatus.ESCALATED.value]}\n"
            f"опубликованы: {counts[MessageStatus.PUBLISHED.value]}\n"
            f"ошибки публикации: {counts[MessageStatus.PUBLISH_FAILED.value]}\n"
            f"всего обращений: {len(records)}"
        )

    async def _apply_action(self, callback_id: str, action: str, message_id: str) -> None:
        try:
            async with self._session_factory() as session:
                service = ApprovalService(session, self._gateway, publish_mode=self._publish_mode)
                if action == "approve":
                    await service.approve(message_id)
                    response_text = "Ответ одобрен и опубликован в текущем режиме"
                else:
                    await service.reject(message_id)
                    response_text = "Черновик отклонён"
        except InvalidMessageStateError:
            response_text = "Обращение уже обработано; повторная операция запрещена"
        except MessageNotFoundError:
            response_text = "Обращение не найдено в базе"
        except PublishingDisabledError:
            response_text = "Публикация отключена в текущем режиме"
        except ApprovalError:
            response_text = "Операция отклонена правилами обработки"
        except Exception:
            response_text = "Внутренняя ошибка; подробности сохранены в логах"
        await self._bot.answer_callback(callback_id, response_text, show_alert=True)

    @staticmethod
    def _extract_chat_id(message: Any) -> str | None:
        if not isinstance(message, dict):
            return None
        chat = message.get("chat")
        if not isinstance(chat, dict):
            return None
        chat_id = chat.get("id")
        return str(chat_id) if isinstance(chat_id, (int, str)) else None

    @staticmethod
    def _notification_from_record(record: Any) -> OperatorNotification:
        event = InboundEvent(
            marketplace=Marketplace(record.marketplace),
            external_id=record.external_id,
            kind=MessageKind(record.kind),
            text=record.text,
            rating=record.rating,
            product_category=record.product_category,
            product_id=record.product_id,
            metadata=record.source_metadata,
        )
        decision = PolicyDecision(
            scenario_id=record.scenario_id or "operator_edited",
            action=RouteAction(record.route_action or RouteAction.REQUIRE_APPROVAL.value),
            risk=RiskLevel(record.risk or RiskLevel.HIGH.value),
            reason="Черновик отредактирован оператором и повторно ожидает подтверждения.",
            draft_text=record.draft_text,
        )
        return OperatorNotification(
            message_id=record.id,
            event=event,
            decision=decision,
            status=MessageStatus.PENDING_APPROVAL,
        )
