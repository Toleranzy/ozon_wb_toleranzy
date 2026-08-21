from marketbot.policies.guardrails import OutputGuardrails


def test_allows_safe_reply() -> None:
    result = OutputGuardrails().check("Спасибо за отзыв! Мы проверим ситуацию.")
    assert result.allowed is True
    assert result.violations == ()


def test_blocks_review_manipulation() -> None:
    result = OutputGuardrails().check("Мы одобрим возврат, если вы удалите отзыв.")
    assert result.allowed is False
    assert "review_manipulation" in result.violations


def test_blocks_off_platform_contact_request() -> None:
    result = OutputGuardrails().check("Напишите нам в личные сообщения.")
    assert result.allowed is False
    assert "off_platform_contact_request" in result.violations
