from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from marketbot.config import Settings
from marketbot.connectors.wildberries import (
    WildberriesAuthenticationError,
    WildberriesClient,
    WildberriesConfigurationError,
    WildberriesError,
    WildberriesPage,
    WildberriesPermissionError,
    WildberriesRateLimitError,
    client_from_settings,
)


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    status: str
    detail: str


async def run_checks(client: WildberriesClient) -> list[CheckResult]:
    checks: list[tuple[str, Callable[[], Awaitable[WildberriesPage]]]] = [
        ("questions", lambda: client.list_questions(take=1)),
        ("feedbacks", lambda: client.list_feedbacks(take=1)),
    ]
    results: list[CheckResult] = []
    for name, check in checks:
        try:
            page = await check()
            results.append(CheckResult(name, "OK", f"read succeeded, items={len(page.items)}"))
        except WildberriesConfigurationError as exc:
            results.append(CheckResult(name, "CONFIG", str(exc)))
        except WildberriesAuthenticationError as exc:
            results.append(CheckResult(name, "AUTH", str(exc)))
        except WildberriesPermissionError as exc:
            results.append(CheckResult(name, "PERMISSION", str(exc)))
        except WildberriesRateLimitError as exc:
            results.append(CheckResult(name, "RATE_LIMIT", str(exc)))
        except WildberriesError as exc:
            results.append(CheckResult(name, "ERROR", str(exc)))
    return results


async def async_main() -> int:
    client = client_from_settings(Settings())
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
