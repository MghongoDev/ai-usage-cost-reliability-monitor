"""Inventory and governance rules: new entities, dormant and unused keys (#41, ADR-0007).

NOW is Thursday 2026-12-17 10:20 UTC. A key or model is seen when it has a
key inventory row or an hourly usage row.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import create_engine, text

from monitor.config import settings
from monitor.rules.governance import key_owner
from monitor.rules.inventory import dormant_key_rule, new_entity_rule, unused_key

NOW = datetime(2026, 12, 17, 10, 20, tzinfo=UTC)
NEW_PARAMS: dict[str, Any] = {"window": "24h"}
DORMANT_PARAMS: dict[str, Any] = {"window": "24h", "dormant_after": "14d"}
UNUSED_PARAMS: dict[str, Any] = {"unused_after": "14d"}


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


def test_a_key_created_long_ago_is_not_new_when_first_listed(db) -> None:
    # A backfill writes usage only, so the first inventory fetch lists keys
    # the monitor never saw. created_at shows they are months old.
    _usage(db, "key_old", NOW - timedelta(days=10))
    _inventory(db, "key_a", NOW - timedelta(hours=2), created=NOW - timedelta(days=90))

    assert _new(db) == []


def test_nothing_is_new_when_the_provider_has_no_data_before_the_window(db) -> None:
    # The first collection on an empty database sees every key at once.
    _inventory(db, "key_a", NOW - timedelta(hours=2))
    _usage(db, "key_a", NOW - timedelta(hours=5))
    _usage(db, "key_b", NOW - timedelta(hours=4))

    assert _new(db) == []


def test_a_creation_time_does_not_count_as_older_provider_data(db) -> None:
    # The first collection on an empty database lists a key the provider
    # created months ago. Its creation time is not data the monitor stored,
    # so the model in its first usage row is not new.
    _inventory(db, "key_a", NOW - timedelta(hours=2), created=NOW - timedelta(days=90))
    _usage(db, "key_a", NOW - timedelta(hours=3))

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


def _dormant(db) -> list[str]:
    with db.connect() as conn:
        return [f.subject for f in dormant_key_rule(conn, DORMANT_PARAMS, NOW)]


def test_a_key_used_again_after_twenty_quiet_days_is_dormant(db) -> None:
    _usage(db, "key_a", NOW - timedelta(days=20))
    _usage(db, "key_a", NOW - timedelta(hours=3))

    assert _dormant(db) == ["anthropic:key_a"]


def test_a_key_used_five_days_ago_is_not_dormant(db) -> None:
    _usage(db, "key_a", NOW - timedelta(days=5))
    _usage(db, "key_a", NOW - timedelta(hours=3))

    assert _dormant(db) == []


def test_a_key_listed_for_twenty_days_and_first_used_now_is_dormant(db) -> None:
    _inventory(db, "key_a", NOW - timedelta(days=20))
    _usage(db, "key_a", NOW - timedelta(hours=3))

    assert _dormant(db) == ["anthropic:key_a"]


def test_a_long_created_key_first_used_now_is_dormant_given_usage_history(db) -> None:
    _usage(db, "key_busy", NOW - timedelta(days=20))
    _inventory(db, "key_a", NOW - timedelta(hours=5), created=NOW - timedelta(days=90))
    _usage(db, "key_a", NOW - timedelta(hours=3))

    assert _dormant(db) == ["anthropic:key_a"]


def test_no_key_is_dormant_without_enough_stored_usage(db) -> None:
    # Five days of usage cannot show a fourteen-day gap.
    _usage(db, "key_busy", NOW - timedelta(days=5))
    _inventory(db, "key_a", NOW - timedelta(hours=5), created=NOW - timedelta(days=90))
    _usage(db, "key_a", NOW - timedelta(hours=3))

    assert _dormant(db) == []


def test_a_new_key_is_not_dormant(db) -> None:
    _inventory(db, "key_a", NOW - timedelta(days=3))
    _usage(db, "key_a", NOW - timedelta(hours=3))

    assert _dormant(db) == []


def test_a_key_that_woke_before_the_window_is_no_longer_dormant(db) -> None:
    # key_a woke 30 hours ago; its use 3 hours ago follows that, so the
    # alert clears once the waking hour leaves the window.
    _usage(db, "key_a", NOW - timedelta(days=20))
    _usage(db, "key_a", NOW - timedelta(hours=30))
    _usage(db, "key_a", NOW - timedelta(hours=3))

    assert _dormant(db) == []


def test_the_dormant_finding_names_the_last_use_before_the_gap(db) -> None:
    _usage(db, "key_a", datetime(2026, 11, 27, 9, 0, tzinfo=UTC))
    _usage(db, "key_a", datetime(2026, 12, 17, 7, 0, tzinfo=UTC))

    with db.connect() as conn:
        (finding,) = dormant_key_rule(conn, DORMANT_PARAMS, NOW)
    assert finding.api_key_id == "key_a"
    assert finding.detail == (
        "Key key_a on anthropic was used at 2026-12-17 07:00 UTC, "
        "its first use since 2026-11-27 09:00 UTC"
    )


def _unused(db) -> list[str]:
    with db.connect() as conn:
        return [f.subject for f in unused_key(conn, UNUSED_PARAMS, NOW)]


def _listed_today(db, key: str, created_days_ago: int = 30, **kw: Any) -> None:
    created = NOW - timedelta(days=created_days_ago)
    _inventory(db, key, NOW - timedelta(hours=1), created=created, **kw)


def test_an_active_key_with_no_usage_for_fourteen_days_is_unused(db) -> None:
    _usage(db, "key_busy", NOW - timedelta(days=20))
    _listed_today(db, "key_a")

    assert _unused(db) == ["anthropic:key_a"]


def test_a_key_used_five_days_ago_is_not_unused(db) -> None:
    _usage(db, "key_a", NOW - timedelta(days=20))
    _usage(db, "key_a", NOW - timedelta(days=5))
    _listed_today(db, "key_a")

    assert _unused(db) == []


def test_a_key_created_three_days_ago_is_not_unused(db) -> None:
    _usage(db, "key_busy", NOW - timedelta(days=20))
    _listed_today(db, "key_a", created_days_ago=3)

    assert _unused(db) == []


def test_an_inactive_key_is_not_unused(db) -> None:
    _usage(db, "key_busy", NOW - timedelta(days=20))
    _listed_today(db, "key_a", status="inactive")

    assert _unused(db) == []


def test_a_key_with_no_status_counts_as_active(db) -> None:
    # OpenAI project keys carry no status field.
    _usage(db, "key_busy", NOW - timedelta(days=20), provider="openai", model="gpt-4o-mini")
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO key_inventory (provider, snapshot_date, api_key_id, created_at, "
                "fetched_at) VALUES ('openai', :day, 'key_a', :created, :fetched)"
            ),
            {
                "day": NOW.date(),
                "created": NOW - timedelta(days=30),
                "fetched": NOW - timedelta(hours=1),
            },
        )

    assert _unused(db) == ["openai:key_a"]


def test_a_key_with_no_creation_time_is_dated_by_its_first_usage(db) -> None:
    # key_a has no created_at and was first listed an hour ago, but its usage
    # 20 days ago shows it is older than fourteen days (ADR-0007).
    _usage(db, "key_a", NOW - timedelta(days=20), provider="openai", model="gpt-4o-mini")
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO key_inventory (provider, snapshot_date, api_key_id, owner, "
                "fetched_at) VALUES ('openai', :day, 'key_a', 'user_01', :fetched)"
            ),
            {"day": NOW.date(), "fetched": NOW - timedelta(hours=1)},
        )

    assert _unused(db) == ["openai:key_a"]


def test_the_unused_finding_names_a_window_shorter_than_a_day(db) -> None:
    _usage(db, "key_busy", NOW - timedelta(days=2))
    _listed_today(db, "key_a")

    with db.connect() as conn:
        (finding,) = unused_key(conn, {"unused_after": "12h"}, NOW)
    assert "no usage for at least 12h; never used" in finding.detail


def test_no_key_is_unused_before_fourteen_days_of_usage_are_stored(db) -> None:
    # The monitor started five days ago, so it cannot tell a key unused for
    # fourteen days from one it has not watched long enough.
    _usage(db, "key_busy", NOW - timedelta(days=5))
    _listed_today(db, "key_a")

    assert _unused(db) == []


def test_a_key_missing_from_the_latest_snapshot_is_not_unused(db) -> None:
    _usage(db, "key_busy", NOW - timedelta(days=20))
    _inventory(db, "key_gone", NOW - timedelta(days=2), created=NOW - timedelta(days=30))
    _listed_today(db, "key_a", created_days_ago=3)

    assert _unused(db) == []


def test_the_unused_finding_names_the_last_use(db) -> None:
    _usage(db, "key_a", datetime(2026, 11, 20, 9, 0, tzinfo=UTC))
    _listed_today(db, "key_a")

    with db.connect() as conn:
        (finding,) = unused_key(conn, UNUSED_PARAMS, NOW)
    assert finding.api_key_id == "key_a"
    assert finding.detail == (
        "Key key_a on anthropic has had no usage for at least 14 days; "
        "last used 2026-11-20 09:00 UTC"
    )


def _ownerless(db) -> list[str]:
    with db.connect() as conn:
        return [f.subject for f in key_owner(conn, {}, NOW)]


def test_a_key_with_no_owner_breaks_governance(db) -> None:
    _listed_today(db, "key_a", owner=None)
    _listed_today(db, "key_b", owner="  ")
    _listed_today(db, "key_c", owner="user_01")

    assert _ownerless(db) == ["anthropic:key_a", "anthropic:key_b"]


def test_only_the_latest_snapshot_is_checked_for_owners(db) -> None:
    # key_a had no owner two days ago; today's snapshot names one.
    _inventory(db, "key_a", NOW - timedelta(days=2), owner=None)
    _listed_today(db, "key_a", owner="user_01")

    assert _ownerless(db) == []


def test_the_owner_finding_names_the_key(db) -> None:
    _listed_today(db, "key_a", owner=None)

    with db.connect() as conn:
        (finding,) = key_owner(conn, {}, NOW)
    assert finding.api_key_id == "key_a"
    assert finding.scope_id == "ws_1"
    assert finding.detail == "Key key_a on anthropic has no owner"
