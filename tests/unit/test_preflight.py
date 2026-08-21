from pydantic import SecretStr

from marketbot.config import Settings
from marketbot.preflight import configuration_errors


def test_local_defaults_are_valid() -> None:
    assert configuration_errors(Settings(_env_file=None)) == []


def test_production_rejects_mock_and_missing_credentials() -> None:
    settings = Settings(app_env="production", inbox_mode="ozon", _env_file=None)
    errors = configuration_errors(settings)
    assert "production requires PostgreSQL, not SQLite" in errors
    assert "OZON_CLIENT_ID is required for INBOX_MODE=ozon" in errors


def test_production_read_only_configuration_is_valid() -> None:
    settings = Settings(
        app_env="production",
        database_url="postgresql+asyncpg://marketbot:secret@db/marketbot",
        inbox_mode="ozon",
        ozon_base_url="https://api-seller.ozon.ru",
        ozon_client_id="client",
        ozon_question_read_api_key=SecretStr("question"),
        ozon_review_read_api_key=SecretStr("review"),
        notification_mode="telegram",
        telegram_bot_token=SecretStr("token"),
        telegram_chat_id="42",
        _env_file=None,
    )
    assert configuration_errors(settings) == []


def test_ozon_write_requires_both_switches() -> None:
    publish_only = Settings(publish_mode="ozon", _env_file=None)
    write_only = Settings(ozon_write_enabled=True, _env_file=None)
    assert "PUBLISH_MODE=ozon requires OZON_WRITE_ENABLED=true" in configuration_errors(
        publish_only
    )
    assert (
        "OZON_WRITE_ENABLED=true requires PUBLISH_MODE=ozon or marketplaces"
        in configuration_errors(write_only)
    )


def test_wildberries_requires_tokens_and_both_write_switches() -> None:
    inbox = Settings(inbox_mode="wildberries", _env_file=None)
    publish = Settings(publish_mode="wildberries", _env_file=None)
    write = Settings(wb_write_enabled=True, _env_file=None)
    assert "WB_READ_API_TOKEN is required for INBOX_MODE=wildberries" in configuration_errors(
        inbox
    )
    assert "PUBLISH_MODE=wildberries requires WB_WRITE_ENABLED=true" in configuration_errors(
        publish
    )
    assert "WB_WRITE_API_TOKEN is required for Wildberries publishing" in configuration_errors(
        publish
    )
    assert (
        "WB_WRITE_ENABLED=true requires PUBLISH_MODE=wildberries or marketplaces"
        in configuration_errors(write)
    )


def test_empty_secret_values_are_missing() -> None:
    settings = Settings(
        inbox_mode="wildberries",
        wb_read_api_token="",
        notification_mode="telegram",
        telegram_bot_token="",
        telegram_chat_id="42",
        _env_file=None,
    )
    errors = configuration_errors(settings)
    assert "WB_READ_API_TOKEN is required for INBOX_MODE=wildberries" in errors
    assert "TELEGRAM_BOT_TOKEN is required for Telegram" in errors


def test_aggregator_mode_requires_non_empty_key() -> None:
    missing = Settings(llm_mode="aggregator", aggregator_api_key="", _env_file=None)
    configured = Settings(
        llm_mode="aggregator", aggregator_api_key="aggregator-key", _env_file=None
    )
    assert "AGGREGATOR_API_KEY is required for LLM_MODE=aggregator" in configuration_errors(
        missing
    )
    assert "AGGREGATOR_API_KEY is required for LLM_MODE=aggregator" not in configuration_errors(
        configured
    )
