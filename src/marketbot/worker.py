from __future__ import annotations

import argparse
import asyncio
import logging

from marketbot.config import get_settings
from marketbot.connectors.factory import inbox_gateway
from marketbot.db.session import get_session_factory
from marketbot.drafting.aggregator import AggregatorDraftGenerator
from marketbot.drafting.base import DraftGenerator
from marketbot.drafting.gemini import GeminiDraftGenerator
from marketbot.notifications.telegram import TelegramOperatorNotifier
from marketbot.services.processor import MessageProcessor


async def run(*, once: bool = False) -> None:
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    # Telegram Bot API keeps the token in the URL path. Never let HTTP client
    # request logs expose it when application logging is set to INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logger = logging.getLogger("marketbot.worker")
    gateway = inbox_gateway(settings)
    draft_generator: DraftGenerator | None = None
    if settings.llm_mode == "gemini":
        if settings.gemini_api_key is None:
            raise RuntimeError("GEMINI_API_KEY is required when LLM_MODE=gemini")
        draft_generator = GeminiDraftGenerator(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
            base_url=settings.gemini_base_url,
        )
    elif settings.llm_mode == "aggregator":
        if settings.aggregator_api_key is None:
            raise RuntimeError("AGGREGATOR_API_KEY is required when LLM_MODE=aggregator")
        draft_generator = AggregatorDraftGenerator(
            api_key=settings.aggregator_api_key,
            model=settings.aggregator_model,
            base_url=settings.aggregator_base_url,
            web_search_enabled=settings.web_search_enabled,
            web_search_max_results=settings.web_search_max_results,
        )
    notifier = None
    if settings.notification_mode == "telegram":
        if settings.telegram_bot_token is None or settings.telegram_chat_id is None:
            raise RuntimeError(
                "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required for Telegram notifications"
            )
        notifier = TelegramOperatorNotifier(
            bot_token=settings.telegram_bot_token,
            chat_id=settings.telegram_chat_id,
            base_url=settings.telegram_base_url,
        )
    processor = MessageProcessor(
        get_session_factory(),
        draft_generator=draft_generator,
        notifier=notifier,
    )

    try:
        while True:
            try:
                summary = await processor.poll_once(gateway)
                logger.info("poll_completed summary=%s", summary)
            except Exception:
                logger.exception("poll_failed")
                if once:
                    raise
            if once:
                return
            await asyncio.sleep(settings.poll_interval_seconds)
    finally:
        await gateway.close()
        if draft_generator is not None:
            await draft_generator.close()
        if notifier is not None:
            await notifier.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Marketplace inbox worker")
    parser.add_argument("--once", action="store_true", help="Poll once and exit")
    args = parser.parse_args()
    asyncio.run(run(once=args.once))


if __name__ == "__main__":
    main()
