from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class GuardrailResult:
    allowed: bool
    violations: tuple[str, ...] = ()


class OutputGuardrails:
    _rules: tuple[tuple[str, re.Pattern[str]], ...] = (
        (
            "review_manipulation",
            re.compile(
                r"(если|в обмен).{0,80}(удал|измен|исправ).{0,40}отзыв|"
                r"(удал|измен|исправ).{0,40}отзыв.{0,80}(возврат|компенс)",
                re.IGNORECASE | re.DOTALL,
            ),
        ),
        (
            "off_platform_contact_request",
            re.compile(
                r"(напишите|свяжитесь|пришлите|отправьте).{0,40}"
                r"(личн|телефон|почт|мессенджер)",
                re.IGNORECASE | re.DOTALL,
            ),
        ),
        (
            "unapproved_compensation",
            re.compile(r"компенсир(уем|овать|ация)", re.IGNORECASE),
        ),
    )

    def check(self, text: str) -> GuardrailResult:
        violations = tuple(name for name, pattern in self._rules if pattern.search(text))
        return GuardrailResult(allowed=not violations, violations=violations)
