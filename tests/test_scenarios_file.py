"""The seven scenarios live in scenarios.yaml and load strictly (#38, ADR-0010).

A scenario's window is its start plus its duration. The loader rejects an
unknown effect type or a missing field, so a typo stops the simulator instead
of silently dropping an incident.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from monitor.simulator.scenarios import ScenarioFileError, active_scenarios, load_scenarios

ROOT = Path(__file__).resolve().parent.parent

SEVEN = {
    "runaway_loop",
    "new_model",
    "slow_usage_drift",
    "provider_outage",
    "collector_outage",
    "dormant_key_wakes",
    "cache_hit_collapse",
}


def test_scenarios_yaml_defines_the_seven_scenarios() -> None:
    scenarios = load_scenarios(ROOT / "scenarios.yaml")

    assert {s.name for s in scenarios} == SEVEN
    for scenario in scenarios:
        assert scenario.ground_truth
        assert scenario.duration > timedelta(0)


def test_shipped_windows_do_not_overlap() -> None:
    scenarios = sorted(load_scenarios(ROOT / "scenarios.yaml"), key=lambda s: s.start)

    for earlier, later in zip(scenarios, scenarios[1:], strict=False):
        assert earlier.end <= later.start, f"{earlier.name} overlaps {later.name}"


def test_slow_drift_runs_for_two_weeks() -> None:
    drift = next(s for s in load_scenarios(ROOT / "scenarios.yaml") if s.name == "slow_usage_drift")

    assert drift.duration == timedelta(days=14)


def test_a_scenario_is_active_from_its_start_until_start_plus_duration(tmp_path: Path) -> None:
    path = tmp_path / "scenarios.yaml"
    path.write_text(
        """
scenarios:
  - name: outage
    start: 2026-10-01T10:00:00Z
    duration: 3h
    ground_truth: probes fail
    effect: {type: collector_outage, provider: openai}
"""
    )
    scenarios = load_scenarios(path)
    start = datetime(2026, 10, 1, 10, tzinfo=UTC)

    assert active_scenarios(scenarios, start - timedelta(seconds=1)) == []
    assert [s.name for s in active_scenarios(scenarios, start)] == ["outage"]
    assert active_scenarios(scenarios, start + timedelta(hours=3)) == []


@pytest.mark.parametrize(
    ("effect", "complaint"),
    [
        ("{type: meteor_strike, provider: openai}", "meteor_strike"),
        ("{type: usage_spike, provider: anthropic, multiplier: 10}", "key"),
    ],
)
def test_a_bad_effect_names_the_scenario_and_the_problem(
    tmp_path: Path, effect: str, complaint: str
) -> None:
    path = tmp_path / "scenarios.yaml"
    path.write_text(
        f"""
scenarios:
  - name: broken
    start: 2026-10-01T10:00:00Z
    duration: 3h
    ground_truth: anything
    effect: {effect}
"""
    )

    with pytest.raises(ScenarioFileError, match="broken") as err:
        load_scenarios(path)
    assert complaint in str(err.value)
