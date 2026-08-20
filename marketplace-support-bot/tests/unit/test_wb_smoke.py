from __future__ import annotations

import httpx
import pytest
from pydantic import SecretStr

from marketbot.config import Settings
from marketbot.connectors.wildberries import WildberriesClient
from marketbot.mock_api.wildberries import create_app
from marketbot.wb_smoke import run_checks


@pytest.mark.asyncio
async def test_smoke_reports_read_access() -> None:
    client = WildberriesClient(
        base_url="http://wb.mock",
        read_token=SecretStr("wb-read"),
        transport=httpx.ASGITransport(app=create_app()),
    )
    try:
        results = await run_checks(client)
    finally:
        await client.close()
    assert [(result.name, result.status) for result in results] == [
        ("questions", "OK"),
        ("feedbacks", "OK"),
    ]


def test_settings_masks_wb_tokens() -> None:
    settings = Settings(_env_file=None, wb_read_api_token="do-not-leak")
    assert "do-not-leak" not in repr(settings)
    assert "**********" in repr(settings)
