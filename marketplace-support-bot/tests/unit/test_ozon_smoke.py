from __future__ import annotations

import httpx
import pytest
from pydantic import SecretStr

from marketbot.config import Settings
from marketbot.connectors.ozon import OzonClient
from marketbot.mock_api.ozon import create_app
from marketbot.ozon_smoke import run_checks


@pytest.mark.asyncio
async def test_smoke_reports_each_read_scope() -> None:
    client = OzonClient(
        base_url="http://ozon.mock",
        client_id="mock-client",
        question_read_key=SecretStr("question-read"),
        review_read_key=SecretStr("review-read"),
        product_read_key=SecretStr("wrong-key"),
        transport=httpx.ASGITransport(app=create_app()),
    )
    try:
        results = await run_checks(client)
    finally:
        await client.close()
    assert [(result.name, result.status) for result in results] == [
        ("questions", "OK"),
        ("reviews", "OK"),
        ("products", "PERMISSION"),
    ]


def test_settings_masks_api_keys() -> None:
    settings = Settings(
        _env_file=None,
        ozon_client_id="client",
        ozon_question_read_api_key="do-not-leak",
    )
    assert "do-not-leak" not in repr(settings)
    assert "**********" in repr(settings)
