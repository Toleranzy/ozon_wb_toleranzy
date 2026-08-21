from pathlib import Path

import pytest
import yaml

from marketbot.domain.models import InboundEvent
from marketbot.policies.engine import PolicyEngine

SCENARIO_FILE = Path(__file__).parents[1] / "fixtures" / "scenarios.yaml"
with SCENARIO_FILE.open(encoding="utf-8") as fixture:
    SCENARIOS = yaml.safe_load(fixture)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[item["id"] for item in SCENARIOS])
def test_policy_scenario(scenario: dict[str, object]) -> None:
    event = InboundEvent.model_validate(scenario["event"])
    expected = scenario["expected"]
    assert isinstance(expected, dict)

    decision = PolicyEngine().decide(event)

    assert decision.scenario_id == expected["scenario_id"]
    assert decision.action.value == expected["action"]
    assert decision.risk.value == expected["risk"]
