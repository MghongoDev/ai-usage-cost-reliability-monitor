"""Inventory rules: new entities, dormant keys, unused keys (#41, ADR-0007).

NOW is Thursday 2026-12-17 10:20 UTC. A key or model is seen when it has a
key inventory row or an hourly usage row.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import create_engine, text

from monitor.config import settings
from monitor.rules.inventory import new_entity_rule

NOW = datetime(2026, 12, 17, 10, 20, tzinfo=UTC)
NEW_PARAMS: dict[str, Any] = {"window": "24h"}


@pytest.fixture()
def db():
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE usage_fact, key_inventory"))
    yield engine
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE usage_fact, key_inventory"))
    engine.dispose()


def _usage(
    db,
    key: str | None,
    start: datetime,
    *,
    provider: str = "anthropic",
    model: str = "claude-haiku-5-5",
    tokens: int = 500,
) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO usage_fact (provider, bucket_start, bucket_width, scope_id, "
                "api_key_id, model, input_uncached) "
                "VALUES (:provider, :start, '1h', 'ws_1', :key, :model, :t)"
            ),
            {"provider": provider, "start": start, "key": key, "model": model, "t": tokens},
        )


def _inventory(
    db,
    key: str,
    fetched: datetime,
    *,
    provider: str = "anthropic",
    owner: str | None = "user_01",
    status: str = "active",
    created: datetime | None = None,
) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO key_inventory (provider, snapshot_date, api_key_id, scope_id, "
                "name, status, owner, created_at, fetched_at) "
                "VALUES (:provider, :day, :key, 'ws_1', :key, :status, :owner, :created, "
                ":fetched)"
            ),
            {
                "provider": provider,
                "day": fetched.date(),
                "key": key,
                "status": status,
                "owner": owner,
                "created": created or fetched,
                "fetched": fetched,
            },
        )


def _new(db) -> list[str]:
    with db.connect() as conn:
        return [f.subject for f in new_entity_rule(conn, NEW_PARAMS, NOW)]


def test_a_key_first_used_within_the_window_is_new(db) -> None:
    _usage(db, "key_old", NOW - timedelta(days=10))
    _usage(db, "key_new", NOW - timedelta(hours=3))

    assert _new(db) == ["key:anthropic:key_new"]


def test_a_key_used_today_but_seen_ten_days_ago_is_not_new(db) -> None:
    # Full history, not the last hour: key_a's first row is ten days old.
    _usage(db, "key_a", NOW - timedelta(days=10))
    _usage(db, "key_a", NOW - timedelta(hours=1))

    assert _new(db) == []


def test_a_key_in_an_old_inventory_snapshot_is_not_new_when_first_used(db) -> None:
    _inventory(db, "key_a", NOW - timedelta(days=10))
    _usage(db, "key_a", NOW - timedelta(hours=1))

    # The model is new: its first usage row is an hour old.
    assert _new(db) == ["model:anthropic:claude-haiku-5-5"]


def test_a_key_first_seen_in_the_inventory_is_new(db) -> None:
    _usage(db, "key_old", NOW - timedelta(days=10))
    _inventory(db, "key_new", NOW - timedelta(hours=2))

    assert _new(db) == ["key:anthropic:key_new"]


def test_nothing_is_new_when_the_provider_has_no_data_before_the_window(db) -> None:
    # The first collection on an empty database sees every key at once.
    _inventory(db, "key_a", NOW - timedelta(hours=2))
    _usage(db, "key_a", NOW - timedelta(hours=5))
    _usage(db, "key_b", NOW - timedelta(hours=4))

    assert _new(db) == []


def test_a_model_first_used_within_the_window_is_new(db) -> None:
    _usage(db, "key_a", NOW - timedelta(days=10), model="claude-haiku-5-5")
    _usage(db, "key_a", NOW - timedelta(hours=2), model="claude-opus-5-5")

    assert _new(db) == ["model:anthropic:claude-opus-5-5"]


def test_a_key_is_new_per_provider(db) -> None:
    _usage(db, "key_a", NOW - timedelta(days=10), provider="openai", model="gpt-4o-mini")
    _usage(db, "key_b", NOW - timedelta(days=10))
    _usage(db, "key_a", NOW - timedelta(hours=2))

    assert _new(db) == ["key:anthropic:key_a"]


def test_the_finding_names_when_the_key_was_first_seen(db) -> None:
    _usage(db, "key_old", NOW - timedelta(days=10))
    _usage(db, "key_new", datetime(2026, 12, 17, 7, 0, tzinfo=UTC))

    with db.connect() as conn:
        (finding,) = new_entity_rule(conn, NEW_PARAMS, NOW)
    assert finding.api_key_id == "key_new"
    assert finding.provider == "anthropic"
    assert finding.detail == "Key key_new on anthropic was first seen at 2026-12-17 07:00 UTC"
