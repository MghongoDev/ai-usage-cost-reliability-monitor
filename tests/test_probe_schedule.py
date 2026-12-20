"""Probes run at a low, configured frequency with random jitter (#37, #45, ADR-0005).

The scheduler runs a cycle every 15 minutes. `probe` sends a provider's probe
once its last stored probe is PROBE_INTERVAL_MINUTES old, less five minutes
for a probe that went out late, and waits a random 0 to PROBE_JITTER_SECONDS
before each probe it sends. A probe that is not due yet is not a skip and
writes no probe_skip row.
"""

from datetime import UTC, datetime, timedelta
from itertools import cycle
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.config import Settings, settings

NOW = datetime(2026, 12, 16, 15, 0, tzinfo=UTC)
TABLES = "probe_result, probe_skip, price_table"


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cli, "_engine", None)
    monkeypatch.setattr(cli, "_utcnow", lambda: NOW)
    monkeypatch.setattr(cli.config.settings, "probe_interval_minutes", 60)
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES}"))
    assert CliRunner().invoke(cli.app, ["seed-prices"]).exit_code == 0
    yield engine
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES}"))
    engine.dispose()


class CountingRunner:
    probed: list[str] = []

    def __init__(self, provider: str, **_: Any) -> None:
        self.provider = provider

    def probe_once(self) -> dict[str, Any]:
        CountingRunner.probed.append(self.provider)
        return {"outcome": "ok", "latency_ms": 1, "status_code": 200}


@pytest.fixture()
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    CountingRunner.probed = []
    monkeypatch.setattr(cli.probe_runner, "ProbeRunner", CountingRunner)
    waited: list[float] = []
    monkeypatch.setattr(cli, "_sleep", waited.append)
    return waited


def _past_probe(db, provider: str, at: datetime) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO probe_result (provider, probed_at, outcome, attempt_count) "
                "VALUES (:provider, :at, 'ok', 1)"
            ),
            {"provider": provider, "at": at},
        )


def test_a_provider_probed_recently_is_not_probed_again(db, sleeps) -> None:
    _past_probe(db, "anthropic", NOW - timedelta(minutes=15))
    _past_probe(db, "openai", NOW - timedelta(minutes=60))

    result = CliRunner().invoke(cli.app, ["probe"])

    assert result.exit_code == 0, result.output
    assert CountingRunner.probed == ["openai"]
    assert "anthropic: not due" in result.output
    with db.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM probe_skip")).scalar_one() == 0


def test_a_provider_never_probed_is_due(db, sleeps) -> None:
    CliRunner().invoke(cli.app, ["probe"])

    assert CountingRunner.probed == ["anthropic", "openai"]


def test_each_probe_waits_a_random_jitter_first(db, sleeps, monkeypatch) -> None:
    monkeypatch.setattr(cli.config.settings, "probe_jitter_seconds", 30)
    monkeypatch.setattr(cli.random, "uniform", lambda low, high: high / 2)

    CliRunner().invoke(cli.app, ["probe"])

    assert sleeps == [15.0, 15.0]


def test_no_jitter_when_no_probe_is_due(db, sleeps, monkeypatch) -> None:
    monkeypatch.setattr(cli.config.settings, "probe_jitter_seconds", 30)
    _past_probe(db, "anthropic", NOW - timedelta(minutes=5))
    _past_probe(db, "openai", NOW - timedelta(minutes=5))

    CliRunner().invoke(cli.app, ["probe"])

    assert sleeps == []


def test_by_default_every_cycle_of_a_day_probes_each_provider(db, monkeypatch) -> None:
    """Jitter makes a probe late, and the next cycle must still send its own (#45)."""
    monkeypatch.setattr(
        cli.config.settings,
        "probe_interval_minutes",
        Settings.model_fields["probe_interval_minutes"].default,
    )
    clock = [NOW]

    class StoringRunner:
        """Stores a probe with the tokens the simulator reports for one."""

        def __init__(self, provider: str, model: str, **_: Any) -> None:
            self.row = {"provider": provider, "model": model}

        def probe_once(self) -> dict[str, Any]:
            with db.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO probe_result (provider, model, probed_at, outcome,"
                        " input_tokens, output_tokens, attempt_count)"
                        " VALUES (:provider, :model, :at, 'ok', 11, 1, 1)"
                    ),
                    {**self.row, "at": clock[0]},
                )
            return {"outcome": "ok", "latency_ms": 1, "status_code": 200}

    def wait(seconds: float) -> None:
        clock[0] += timedelta(seconds=seconds)

    waits = cycle([30.0, 30.0, 0.0, 0.0])  # the longest wait, then none
    monkeypatch.setattr(cli.probe_runner, "ProbeRunner", StoringRunner)
    monkeypatch.setattr(cli, "_utcnow", lambda: clock[0])
    monkeypatch.setattr(cli, "_sleep", wait)
    monkeypatch.setattr(cli.random, "uniform", lambda low, high: next(waits))

    midnight = datetime(2026, 12, 17, tzinfo=UTC)
    for number in range(96):
        clock[0] = midnight + timedelta(minutes=15 * number)
        CliRunner().invoke(cli.app, ["probe"])

    with db.connect() as conn:
        sent = conn.execute(text("SELECT provider, count(*) FROM probe_result GROUP BY 1")).all()
        skipped = conn.execute(text("SELECT count(*) FROM probe_skip")).scalar_one()
    assert dict(map(tuple, sent)) == {"anthropic": 96, "openai": 96}
    assert skipped == 0, "the spend cap stopped normal probing"


def test_a_second_run_in_the_same_cycle_does_not_probe_again(db, sleeps, monkeypatch) -> None:
    monkeypatch.setattr(cli.config.settings, "probe_interval_minutes", 15)
    _past_probe(db, "anthropic", NOW - timedelta(minutes=9))
    _past_probe(db, "openai", NOW - timedelta(minutes=10))

    CliRunner().invoke(cli.app, ["probe"])

    assert CountingRunner.probed == ["openai"]
