from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["local", "test", "staging", "production"] = "local"
    database_url: str = "sqlite+aiosqlite:///./marketbot.db"
    mock_marketplace_url: str = "http://127.0.0.1:8081"
    inbox_mode: Literal["mock", "ozon", "wildberries"] = "mock"
    ozon_base_url: str = "https://api-seller.ozon.ru"
    ozon_client_id: str | None = None
    ozon_question_read_api_key: SecretStr | None = None
    ozon_review_read_api_key: SecretStr | None = None
    ozon_product_read_api_key: SecretStr | None = None
    ozon_question_write_api_key: SecretStr | None = None
    ozon_review_write_api_key: SecretStr | None = None
    ozon_write_enabled: bool = False
    ozon_retry_attempts: int = Field(default=3, ge=1, le=10)
    ozon_retry_backoff_seconds: float = Field(default=0.25, ge=0, le=30)
    wb_base_url: str = "https://feedbacks-api.wildberries.ru"
    wb_read_api_token: SecretStr | None = None
    wb_write_api_token: SecretStr | None = None
    wb_write_enabled: bool = False
    wb_retry_attempts: int = Field(default=3, ge=1, le=10)
    wb_retry_backoff_seconds: float = Field(default=0.35, ge=0, le=30)
    llm_mode: Literal["disabled", "gemini", "aggregator"] = "disabled"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-2.5-flash-lite"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    aggregator_api_key: SecretStr | None = None
    aggregator_base_url: str = "https://polza.ai/api/v1"
    aggregator_model: str = "google/gemini-2.5-flash-lite"
    web_search_enabled: bool = False
    web_search_max_results: int = Field(default=3, ge=1, le=10)
    notification_mode: Literal["disabled", "telegram"] = "disabled"
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None
    telegram_base_url: str = "https://api.telegram.org"
    publish_mode: Literal[
        "disabled", "mock", "ozon", "wildberries", "marketplaces"
    ] = "disabled"
    poll_interval_seconds: float = Field(default=5.0, ge=0.1, le=3600)
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
