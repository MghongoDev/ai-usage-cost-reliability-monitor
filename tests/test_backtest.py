"""The backtest runs the real commands over simulated time and judges the alerts (#46, ADR-0016).

These runs are short: a few simulated hours each, against their own empty
database. The full backtest, and the check that its table is unchanged, run
in CI's backtest job.
"""

import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from monitor.backtest import (
    Alert,
    IncidentResult,
    Report,
    detect,
    false_alerts,
    load_plan,
    render,
    run_cycles,
    unexplained,
)
from monitor.config import settings
from monitor.simulator.scenarios import Scenario

ROOT = Path(__file__).resolve().parents[1]
PLAN = load_plan(ROOT / "backtest.yaml")


def scenario(name: str, start: datetime, hours: int, effect: dict[str, object]) -> Scenario:
    return Scenario.model_validate(
        {
            "name": name,
            "start": start,
            "duration": f"{hours}h",
            "ground_truth": f"{name}, for the test",
            "effect": effect,
        }
    )


RUNAWAY = scenario(
    "runaway_loop",
    datetime(2026, 10, 1, 12, tzinfo=UTC),
    3,
    {"type": "usage_spike", "provider": "anthropic", "key": "apikey_01", "multiplier": 10},
)


def test_a_runaway_loop_is_caught_by_the_anomaly_rule() -> None:
    run = run_cycles(
        settings.database_url,
        seed=42,
        scenarios=[RUNAWAY],
        start=RUNAWAY.start - timedelta(hours=1),
        end=RUNAWAY.start + RUNAWAY.duration,
        plan=PLAN,
    )

    result = detect(RUNAWAY, run.alerts, clean=[], follow=timedelta(0))

    assert result.caught_by == "usage.anomaly"
    assert result.delay is not None
    assert timedelta(0) < result.delay <= RUNAWAY.duration


def test_a_probe_that_waits_past_the_timeout_counts_as_a_timeout() -> None:
    outage = scenario(
        "provider_outage",
        datetime(2026, 10, 8, 10, tzinfo=UTC),
        1,
        {"type": "probe_outage", "provider": "anthropic", "timeout_share": 1, "delay_seconds": 35},
    )

    run = run_cycles(
        settings.database_url,
        seed=42,
        scenarios=[outage],
        start=outage.start,
        end=outage.start + outage.duration,
        plan=PLAN,
    )

    assert run.probe_outcomes["anthropic"] == {"timeout": 4}
    assert run.probe_outcomes["openai"] == {"ok": 4}


def test_a_collector_outage_fails_collect_and_the_cycles_go_on() -> None:
    outage = scenario(
        "collector_outage",
        datetime(2026, 10, 9, tzinfo=UTC),
        1,
        {"type": "collector_outage", "provider": "openai"},
    )

    run = run_cycles(
        settings.database_url,
        seed=42,
        scenarios=[outage],
        start=outage.start - PLAN.cycle_every,  # the backfill runs before the outage
        end=outage.start + outage.duration,
        plan=PLAN,
    )

    assert run.failed_collects == 4
    assert sum(run.probe_outcomes["openai"].values()) == 5


def test_clean_data_raises_only_the_alerts_the_plan_expects() -> None:
    start = datetime(2026, 10, 1, tzinfo=UTC)

    run = run_cycles(
        settings.database_url,
        seed=42,
        scenarios=[],
        start=start,
        end=start + timedelta(hours=1),
        plan=PLAN,
    )

    fired = sorted((a.rule_id, a.api_key_id) for a in run.alerts)
    unused = [("governance.unused_key", f"apikey_0{n}") for n in range(5, 9)]
    assert [f for f in fired if f[0] == "governance.unused_key"] == unused
    assert len([f for f in fired if f[0] == "governance.key_naming"]) == 12
    assert false_alerts(run.alerts, PLAN) == []


def alert(at: datetime, rule_id: str, provider: str, key: str | None = None) -> Alert:
    return Alert(at=at, rule_id=rule_id, provider=provider, api_key_id=key, scope_id=None)


def test_an_alert_the_clean_run_also_raises_is_not_a_detection() -> None:
    during = RUNAWAY.start + timedelta(hours=1)
    naming = alert(during, "governance.key_naming", "anthropic", "apikey_01")
    anomaly = alert(during + timedelta(minutes=15), "usage.anomaly", "anthropic", "apikey_01")
    elsewhere = alert(during, "usage.anomaly", "anthropic", "apikey_02")

    result = detect(RUNAWAY, [naming, elsewhere, anomaly], clean=[naming], follow=PLAN.follow)

    assert result.caught_by == "usage.anomaly"
    assert result.delay == timedelta(hours=1, minutes=15)


def test_a_miss_names_the_rule_that_would_catch_it() -> None:
    report = Report(
        seed=7,
        incidents=[IncidentResult(RUNAWAY, caught_by=None, delay=None, also=[])],
        clean_alerts=[],
        false_alerts=[],
    )

    table = render(report, replace(PLAN, known_misses={"runaway_loop": "a per-key spend rule"}))

    assert "| runaway_loop |" in table
    assert "known miss: a per-key spend rule" in table
    assert f"tuned on seed {PLAN.tuning_seed}" in table.lower()


def test_a_miss_nobody_explained_is_shown_and_fails_the_backtest() -> None:
    report = Report(
        seed=7,
        incidents=[IncidentResult(RUNAWAY, caught_by=None, delay=None, also=[])],
        clean_alerts=[],
        false_alerts=[],
    )

    table = render(report, replace(PLAN, known_misses={}))

    assert "| runaway_loop |" in table
    assert "no reason given" in table
    assert unexplained(report, replace(PLAN, known_misses={})) == ["runaway_loop"]
    known = replace(PLAN, known_misses={"runaway_loop": "a per-key spend rule"})
    assert unexplained(report, known) == []


def test_a_run_leaves_the_processs_loggers_working() -> None:
    """The collectors log unknown fields; a backtest must not silence them."""
    logger = logging.getLogger("monitor.collectors.example")
    start = datetime(2026, 10, 1, tzinfo=UTC)

    run_cycles(
        settings.database_url,
        seed=42,
        scenarios=[],
        start=start,
        end=start + PLAN.cycle_every,
        plan=PLAN,
    )

    assert not logger.disabled
