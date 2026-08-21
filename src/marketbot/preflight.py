from __future__ import annotations

import sys

from marketbot.config import Settings


def _missing(secret: object) -> bool:
    return secret is None or not getattr(secret, "get_secret_value", lambda: "")()


def configuration_errors(settings: Settings) -> list[str]:
    errors: list[str] = []
    if settings.app_env == "production":
        if settings.database_url.startswith("sqlite"):
            errors.append("production requires PostgreSQL, not SQLite")
        if settings.inbox_mode == "mock":
            errors.append("production cannot use INBOX_MODE=mock")
        if settings.inbox_mode == "ozon" and (
            "127.0.0.1" in settings.ozon_base_url or "mock" in settings.ozon_base_url
        ):
            errors.append("production OZON_BASE_URL must point to the real API")
        if settings.inbox_mode == "wildberries" and (
            "127.0.0.1" in settings.wb_base_url or "mock" in settings.wb_base_url
        ):
            errors.append("production WB_BASE_URL must point to the real API")
    if settings.inbox_mode == "ozon":
        if not settings.ozon_client_id:
            errors.append("OZON_CLIENT_ID is required for INBOX_MODE=ozon")
        if _missing(settings.ozon_question_read_api_key):
            errors.append("OZON_QUESTION_READ_API_KEY is required for INBOX_MODE=ozon")
        if _missing(settings.ozon_review_read_api_key):
            errors.append("OZON_REVIEW_READ_API_KEY is required for INBOX_MODE=ozon")
    if settings.notification_mode == "telegram":
        if _missing(settings.telegram_bot_token):
            errors.append("TELEGRAM_BOT_TOKEN is required for Telegram")
        if not settings.telegram_chat_id:
            errors.append("TELEGRAM_CHAT_ID is required for Telegram")
    if settings.llm_mode == "aggregator" and _missing(settings.aggregator_api_key):
        errors.append("AGGREGATOR_API_KEY is required for LLM_MODE=aggregator")
    if settings.inbox_mode == "wildberries" and _missing(settings.wb_read_api_token):
        errors.append("WB_READ_API_TOKEN is required for INBOX_MODE=wildberries")
    if settings.publish_mode in {"ozon", "marketplaces"} and not settings.ozon_write_enabled:
        errors.append("PUBLISH_MODE=ozon requires OZON_WRITE_ENABLED=true")
    if settings.ozon_write_enabled and settings.publish_mode not in {"ozon", "marketplaces"}:
        errors.append("OZON_WRITE_ENABLED=true requires PUBLISH_MODE=ozon or marketplaces")
    if settings.publish_mode in {"wildberries", "marketplaces"} and not settings.wb_write_enabled:
        errors.append("PUBLISH_MODE=wildberries requires WB_WRITE_ENABLED=true")
    if settings.wb_write_enabled and settings.publish_mode not in {
        "wildberries",
        "marketplaces",
    }:
        errors.append("WB_WRITE_ENABLED=true requires PUBLISH_MODE=wildberries or marketplaces")
    if settings.publish_mode in {"wildberries", "marketplaces"} and _missing(
        settings.wb_write_api_token
    ):
        errors.append("WB_WRITE_API_TOKEN is required for Wildberries publishing")
    return errors


def main() -> None:
    settings = Settings()
    errors = configuration_errors(settings)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
    print(
        "OK: configuration is safe "
        f"(env={settings.app_env}, inbox={settings.inbox_mode}, "
        f"publish={settings.publish_mode}, notifications={settings.notification_mode})"
    )


if __name__ == "__main__":
    main()
