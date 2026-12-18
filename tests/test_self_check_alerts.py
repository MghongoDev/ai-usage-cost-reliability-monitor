"""Self-check rules fire and resolve through `monitor rules` (#42, ADR-0009).

Runs the `rules` command with the repository's rules.yaml at fixed times, and
reads each alert's state from alert_event.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.config import settings

TABLES = "alert_event, collector_run, probe_skip, usage_fact, key_inventory"
START = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
SOURCES = ["anthropic.usage", "anthropic.cost", "openai.usage", "openai.cost"]


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cli, "_engine", None)
    monkeypatch.setattr(cli.config.settings, "slack_webhook_url", "")
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES}"))
    yield engine
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES}"))
    engine.dispose()


def succeeded(db, source: str, at: datetime) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO collector_run (source, window_start, window_end, rows_written,"
                " success, started_at, finished_at)"
                " VALUES (:source, :at, :at, 1, true, :at, :at)"
            ),
            {"source": source, "at": at},
        )


def rules_at(monkeypatch: pytest.MonkeyPatch, now: datetime) -> str:
    monkeypatch.setattr(cli, "_utcnow", lambda: now)
    result = CliRunner().invoke(cli.app, ["rules"])
    assert result.exit_code == 0, result.output
    return result.output


def state(db, fingerprint: str) -> str | None:
    with db.connect() as conn:
        return conn.execute(
            text("SELECT state FROM alert_event WHERE fingerprint = :f"), {"f": fingerprint}
        ).scalar_one_or_none()


def test_a_stale_collector_fires_then_resolves_once_it_runs_again(
    db, monkeypatch: pytest.MonkeyPatch
) -> None:
    for source in SOURCES:
        age = timedelta(hours=2) if source == "openai.usage" else timedelta(minutes=5)
        succeeded(db, source, START - age)

    output = rules_at(monkeypatch, START)

    assert state(db, "monitor.collector_stale:openai.usage") == "firing"
    assert state(db, "monitor.collector_stale:anthropic.usage") is None
    assert output.count("FIRING: A collector source has had no successful run") == 1

    later = START + timedelta(minutes=15)
    for source in SOURCES:
        succeeded(db, source, later)
    rules_at(monkeypatch, later)
    # resolve_after is 2: one clean evaluation is not enough.
    assert state(db, "monitor.collector_stale:openai.usage") == "firing"
    rules_at(monkeypatch, later + timedelta(minutes=15))

    assert state(db, "monitor.collector_stale:openai.usage") == "resolved"


def test_the_probe_cap_alert_fires_and_resolves_when_the_cap_resets(
    db, monkeypatch: pytest.MonkeyPatch
) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO probe_skip (provider, skipped_at, reason, spent_usd, cap_usd)"
                " VALUES ('openai', :at, 'spend_cap', 0.51, 0.50)"
            ),
            {"at": START - timedelta(hours=1)},
        )

    output = rules_at(monkeypatch, START)

    assert state(db, "monitor.probe_spend_cap:openai") == "firing"
    assert output.count("FIRING: The daily probe spend cap stopped probing") == 1

    rules_at(monkeypatch, datetime(2026, 12, 19, 0, 5, tzinfo=UTC))

    assert state(db, "monitor.probe_spend_cap:openai") == "resolved"
