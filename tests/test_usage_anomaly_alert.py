"""A spike over several hours raises one usage anomaly alert (#40, ADR-0006).

Runs the `rules` command, with the repository's rules.yaml, every 15 minutes
from 10:05 to 12:50 while key_a spikes at 09:00, 10:00 and 11:00. Each
evaluation scores a different hour, but the fingerprint is rule plus key, so
the store holds one alert and the console sink prints one firing notice.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.config import settings

TABLES = "usage_fact, alert_event, key_inventory"
FIRST_SPIKE = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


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


def _usage(db, start: datetime, tokens: int) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO usage_fact (provider, bucket_start, bucket_width, scope_id, "
                "api_key_id, model, input_uncached) "
                "VALUES ('anthropic', :start, '1h', 'ws_1', 'key_a', 'claude-haiku-5-5', :t)"
            ),
            {"start": start, "t": tokens},
        )


def test_a_three_hour_spike_is_one_alert(db, monkeypatch: pytest.MonkeyPatch) -> None:
    for hour in range(3):
        start = FIRST_SPIKE + timedelta(hours=hour)
        for week in range(1, 5):
            _usage(db, start - timedelta(weeks=week), 1_000)
        _usage(db, start, 80_000)

    output = ""
    now = datetime(2026, 12, 17, 10, 5, tzinfo=UTC)
    while now <= datetime(2026, 12, 17, 12, 50, tzinfo=UTC):
        monkeypatch.setattr(cli, "_utcnow", lambda now=now: now)
        result = CliRunner().invoke(cli.app, ["rules"])
        assert result.exit_code == 0, result.output
        output += result.output
        now += timedelta(minutes=15)

    with db.connect() as conn:
        alerts = conn.execute(
            text("SELECT fingerprint, state FROM alert_event WHERE rule_id = 'usage.anomaly'")
        ).fetchall()
    assert [tuple(a) for a in alerts] == [("usage.anomaly:anthropic:key_a", "firing")]
    # One firing notice, and no reminder inside the 4-hour reminder interval.
    # No collector has run here, so count only this rule's notices.
    summary = "A key's hourly token use is far above its usual level for that hour"
    assert f"STILL FIRING: {summary}" not in output
    assert output.count(f"FIRING: {summary}") == 1
