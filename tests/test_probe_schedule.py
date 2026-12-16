"""Probes run at a low, configured frequency with random jitter (#37, ADR-0005).

The scheduler runs a cycle every 15 minutes. `probe` sends a provider's probe
only when its last stored probe is at least PROBE_INTERVAL_MINUTES old, and
waits a random 0 to PROBE_JITTER_SECONDS before each probe it sends. A probe
that is not due yet is not a skip and writes no probe_skip row.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.config import settings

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
