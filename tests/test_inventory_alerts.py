"""Inventory rules raise one alert per key through `monitor rules` (#41, ADR-0007).

Runs the `rules` command, with the repository's rules.yaml, every 15 minutes
for three hours. The store must hold one alert per subject, and the console
sink must print one firing notice for it.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.config import settings

TABLES = "usage_fact, alert_event, key_inventory"
START = datetime(2026, 12, 17, 10, 5, tzinfo=UTC)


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


def _usage(db, key: str, start: datetime) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO usage_fact (provider, bucket_start, bucket_width, scope_id, "
                "api_key_id, model, input_uncached) "
                "VALUES ('anthropic', :start, '1h', 'ws_1', :key, 'claude-haiku-5-5', 500)"
            ),
            {"start": start, "key": key},
        )


def _run_every_15_minutes(monkeypatch: pytest.MonkeyPatch, hours: int = 3) -> str:
    output = ""
    now = START
    while now < START + timedelta(hours=hours):
        monkeypatch.setattr(cli, "_utcnow", lambda now=now: now)
        result = CliRunner().invoke(cli.app, ["rules"])
        assert result.exit_code == 0, result.output
        output += result.output
        now += timedelta(minutes=15)
    return output


def _alerts(db, rule_id: str) -> list[tuple[str, str]]:
    with db.connect() as conn:
        rows = conn.execute(
            text("SELECT fingerprint, state FROM alert_event WHERE rule_id = :r"),
            {"r": rule_id},
        ).fetchall()
    return [tuple(r) for r in rows]


def test_a_new_key_is_one_alert(db, monkeypatch: pytest.MonkeyPatch) -> None:
    _usage(db, "key_old", START - timedelta(days=10))
    _usage(db, "key_new", START - timedelta(hours=2))

    output = _run_every_15_minutes(monkeypatch)

    assert _alerts(db, "inventory.new_entity") == [
        ("inventory.new_entity:key:anthropic:key_new", "firing")
    ]
    # No collector has run here, so count only this rule's notice.
    assert output.count("FIRING: A key or model was seen for the first time") == 1


def test_a_dormant_key_used_again_is_one_alert(db, monkeypatch: pytest.MonkeyPatch) -> None:
    _usage(db, "key_a", START - timedelta(days=20))
    _usage(db, "key_a", START - timedelta(hours=2))
    _usage(db, "key_a", START + timedelta(hours=1))

    output = _run_every_15_minutes(monkeypatch)

    assert _alerts(db, "inventory.dormant_key") == [
        ("inventory.dormant_key:anthropic:key_a", "firing")
    ]
    assert output.count("FIRING: A key with no usage for two weeks was used again") == 1


def test_an_unused_key_is_one_alert(db, monkeypatch: pytest.MonkeyPatch) -> None:
    _usage(db, "key_busy", START - timedelta(days=20))
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO key_inventory (provider, snapshot_date, api_key_id, name, status, "
                "owner, created_at, fetched_at) VALUES ('anthropic', :day, 'key_idle', "
                "'key_idle', 'active', 'user_01', :created, :fetched)"
            ),
            {"day": START.date(), "created": START - timedelta(days=30), "fetched": START},
        )

    output = _run_every_15_minutes(monkeypatch)

    assert _alerts(db, "governance.unused_key") == [
        ("governance.unused_key:anthropic:key_idle", "firing")
    ]
    # key_idle is also new to the inventory, so count only this rule's notice.
    assert output.count("FIRING: An active key has had no usage") == 1


def test_a_key_with_no_owner_is_one_alert(db, monkeypatch: pytest.MonkeyPatch) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO key_inventory (provider, snapshot_date, api_key_id, name, status, "
                "fetched_at) VALUES ('anthropic', :day, 'key_a', 'key_a', 'active', :fetched)"
            ),
            {"day": START.date(), "fetched": START},
        )

    output = _run_every_15_minutes(monkeypatch)

    assert _alerts(db, "governance.key_owner") == [
        ("governance.key_owner:anthropic:key_a", "firing")
    ]
    assert output.count("FIRING: An API key has no owner") == 1
