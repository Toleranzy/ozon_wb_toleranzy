from __future__ import annotations

import asyncio
import logging

from marketbot.config import get_settings
from marketbot.connectors.factory import publication_gateway
from marketbot.db.session import get_session_factory
from marketbot.notifications.telegram import TelegramOperatorNotifier
from marketbot.services.telegram_operator import TelegramOperatorController


async def run() -> None:
    settings = get_settings()
    if settings.telegram_bot_token is None or settings.telegram_chat_id is None:
        raise RuntimeError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required")
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    # Telegram Bot API keeps the token in the URL path. HTTP request logs would
    # otherwise reveal it verbatim at INFO level.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    bot = TelegramOperatorNotifier(
        bot_token=settings.telegram_bot_token,
        chat_id=settings.telegram_chat_id,
        base_url=settings.telegram_base_url,
    )
    gateway = publication_gateway(settings)
    controller = TelegramOperatorController(
        get_session_factory(),
        gateway,
        bot,
        publish_mode=settings.publish_mode,
    )
    offset: int | None = None
    try:
        while True:
            try:
                offset = await controller.poll_once(offset)
            except Exception:
                logging.getLogger("marketbot.telegram_worker").exception("telegram_poll_failed")
                await asyncio.sleep(2)
    finally:
        await gateway.close()
        await bot.close()


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
