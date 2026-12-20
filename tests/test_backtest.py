"""The backtest runs the real commands over simulated time and judges the alerts (#46, ADR-0016).

These runs are short: a few simulated hours each, against their own empty
database. The full backtest, and the check that its table is unchanged, run
in CI's backtest job.
"""

import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from monitor.backtest import (
    Alert,
    IncidentResult,
    Report,
    Run,
    detect,
    failed_collects_unexplained,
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

    result = detect(RUNAWAY, run.alerts, clean=[], lead=PLAN.lead, follow=timedelta(0))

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

    result = detect(
        RUNAWAY, [naming, elsewhere, anomaly], clean=[naming], lead=PLAN.lead, follow=PLAN.follow
    )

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
    assert f"tuning seed {PLAN.tuning_seed}" in table.lower()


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


def test_a_clean_alert_long_before_the_incident_does_not_hide_it() -> None:
    weeks_later = RUNAWAY.start + timedelta(days=19)
    clean = [alert(weeks_later, "usage.anomaly", "anthropic", "apikey_01")]
    caught = alert(RUNAWAY.start + timedelta(hours=1), "usage.anomaly", "anthropic", "apikey_01")

    result = detect(RUNAWAY, [caught], clean=clean, lead=PLAN.lead, follow=PLAN.follow)

    assert result.caught_by == "usage.anomaly"


def test_the_tuning_and_report_seeds_must_differ(tmp_path: Path) -> None:
    text = (ROOT / "backtest.yaml").read_text().replace("report_seed: 7", "report_seed: 42")
    (tmp_path / "backtest.yaml").write_text(text)

    with pytest.raises(ValueError, match="seed"):
        load_plan(tmp_path / "backtest.yaml")


def test_an_expected_alert_that_fires_again_is_a_false_alert() -> None:
    start = datetime(2026, 10, 1, tzinfo=UTC)
    first = alert(start, "governance.key_naming", "openai", "key_01")
    again = alert(start + timedelta(days=3), "governance.key_naming", "openai", "key_01")

    assert false_alerts([first, again], PLAN) == [again]


def test_a_collect_that_fails_outside_a_collector_outage_is_an_error() -> None:
    clean = Run(alerts=[], probe_outcomes={}, failed_collects=1)
    outage = scenario(
        "collector_outage",
        datetime(2026, 10, 9, tzinfo=UTC),
        1,
        {"type": "collector_outage", "provider": "openai"},
    )

    assert failed_collects_unexplained([[], [outage], [RUNAWAY]], [clean, clean, clean]) == [
        "clean data",
        "runaway_loop",
    ]
