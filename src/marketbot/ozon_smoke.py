from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from marketbot.config import Settings
from marketbot.connectors.ozon import (
    OzonAuthenticationError,
    OzonClient,
    OzonConfigurationError,
    OzonError,
    OzonPage,
    OzonPermissionError,
    OzonRateLimitError,
    client_from_settings,
)


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    status: str
    detail: str


async def run_checks(client: OzonClient) -> list[CheckResult]:
    checks: list[tuple[str, Callable[[], Awaitable[OzonPage]]]] = [
        ("questions", lambda: client.list_questions(limit=1)),
        ("reviews", lambda: client.list_reviews(limit=1)),
        ("products", lambda: client.list_products(limit=1)),
    ]
    results: list[CheckResult] = []
    for name, check in checks:
        try:
            page = await check()
            count = len(page.items)
            results.append(CheckResult(name, "OK", f"read succeeded, items={count}"))
        except OzonConfigurationError as exc:
            results.append(CheckResult(name, "CONFIG", str(exc)))
        except OzonAuthenticationError as exc:
            results.append(CheckResult(name, "AUTH", str(exc)))
        except OzonPermissionError as exc:
            results.append(CheckResult(name, "PERMISSION", str(exc)))
        except OzonRateLimitError as exc:
            results.append(CheckResult(name, "RATE_LIMIT", str(exc)))
        except OzonError as exc:
            results.append(CheckResult(name, "ERROR", str(exc)))
    return results


async def async_main() -> int:
    settings = Settings()
    client = client_from_settings(settings)
    try:
        results = await run_checks(client)
    finally:
        await client.close()
    for result in results:
        print(f"{result.name}: {result.status} — {result.detail}")
    if all(result.status == "OK" for result in results):
        return 0
    if all(result.status == "CONFIG" for result in results):
        return 2
    return 1


def main() -> None:
    raise SystemExit(asyncio.run(async_main()))


if __name__ == "__main__":
    main()
