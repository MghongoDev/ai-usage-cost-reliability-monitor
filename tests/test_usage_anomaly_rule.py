"""The robust_z rule scores each key's last completed hour (#40, ADR-0006).

NOW is Thursday 2026-12-17 10:20 UTC, so the last completed hour starts at
09:00, and its baseline is 09:00 on the four Thursdays before. The 10:00
bucket is still filling and is never scored.
"""

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import create_engine, text

from monitor.config import settings
from monitor.rules.anomaly import last_completed_hour, robust_z_rule

NOW = datetime(2026, 12, 17, 10, 20, tzinfo=UTC)
SCORED = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
PARAMS: dict[str, Any] = {"threshold": 3.5, "min_tokens": 1000, "baseline_weeks": 4}


@pytest.fixture()
def db():
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE usage_fact"))
    yield engine
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE usage_fact"))
    engine.dispose()


def _usage(
    db,
    key: str | None,
    start: datetime,
    tokens: int,
    *,
    provider: str = "anthropic",
    model: str = "claude-haiku-5-5",
    requests: int | None = None,
    width: str = "1h",
) -> None:
    # Split the tokens between input and output so the rule must add columns.
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO usage_fact (provider, bucket_start, bucket_width, scope_id, "
                "api_key_id, model, requests, input_uncached, output_tokens) "
                "VALUES (:provider, :start, :width, 'ws_1', :key, :model, :requests, :i, :o)"
            ),
            {
                "provider": provider,
                "start": start,
                "key": key,
                "model": model,
                "requests": requests,
                "width": width,
                "i": tokens - tokens // 4,
                "o": tokens // 4,
            },
        )


def _history(db, key: str | None, tokens: int, weeks: int = 4, **kw: Any) -> None:
    for w in range(1, weeks + 1):
        _usage(db, key, SCORED - timedelta(weeks=w), tokens, **kw)


def _subjects(db) -> list[str]:
    with db.connect() as conn:
        return [f.subject for f in robust_z_rule(conn, PARAMS, NOW)]


def test_each_key_is_scored_on_its_own(db) -> None:
    # The provider total is 101,000 tokens in every hour, so a provider-wide
    # score sees nothing. key_a jumps from 1,000 to 50,000; key_b falls.
    _history(db, "key_a", 1_000)
    _history(db, "key_b", 100_000)
    _usage(db, "key_a", SCORED, 50_000)
    _usage(db, "key_b", SCORED, 51_000)

    assert _subjects(db) == ["anthropic:key_a"]


def test_a_keys_models_are_added_together(db) -> None:
    _history(db, "key_a", 1_000)
    _usage(db, "key_a", SCORED, 25_000, model="claude-haiku-5-5")
    _usage(db, "key_a", SCORED, 25_000, model="claude-sonnet-5")

    with db.connect() as conn:
        (finding,) = robust_z_rule(conn, PARAMS, NOW)
    assert finding.subject == "anthropic:key_a"
    assert finding.api_key_id == "key_a"
    assert finding.provider == "anthropic"
    assert finding.amount == "50000 tokens"
    assert "baseline median 1000 tokens" in finding.detail


def test_the_current_partial_hour_is_not_scored(db) -> None:
    _history(db, "key_a", 1_000)
    _usage(db, "key_a", SCORED, 1_000)
    _usage(db, "key_a", SCORED + timedelta(hours=1), 900_000)

    assert _subjects(db) == []


def test_the_baseline_leaves_out_the_scored_bucket(db) -> None:
    # Two weeks of history. Counted with the scored hour, the baseline would
    # be 1,000, 1,000 and 50,000: three points, median 1,000, a huge score.
    # Without it there are two points, too few to score.
    _history(db, "key_a", 1_000, weeks=2)
    _usage(db, "key_a", SCORED, 50_000)

    assert _subjects(db) == []


def test_rows_with_no_request_count_are_scored_by_tokens(db) -> None:
    # Anthropic usage rows carry no request count.
    _history(db, "key_a", 1_000, requests=None)
    _usage(db, "key_a", SCORED, 50_000, requests=None)

    assert _subjects(db) == ["anthropic:key_a"]


def test_an_hour_under_the_token_floor_is_not_scored(db) -> None:
    # 900 tokens against a baseline of 10 scores far above 3.5, but is
    # under the 1,000-token floor.
    _history(db, "key_a", 10)
    _usage(db, "key_a", SCORED, 900)

    assert _subjects(db) == []


def test_usage_with_no_key_is_not_scored(db) -> None:
    _history(db, None, 1_000)
    _usage(db, None, SCORED, 50_000)

    assert _subjects(db) == []


def test_keys_with_the_same_id_at_two_providers_are_separate(db) -> None:
    _history(db, "key_a", 1_000, provider="anthropic")
    _history(db, "key_a", 1_000, provider="openai", model="gpt-4o-mini")
    _usage(db, "key_a", SCORED, 1_000, provider="anthropic")
    _usage(db, "key_a", SCORED, 50_000, provider="openai", model="gpt-4o-mini")

    assert _subjects(db) == ["openai:key_a"]


def test_a_usually_idle_key_that_spikes_is_scored(db) -> None:
    # Idle hours store no row. key_a was first seen five weeks ago, so each
    # of the four baseline hours with no row counts as 0 tokens: baseline
    # 0, 0, 0, 0, MAD floored to 1, and 50,000 tokens scores far above 3.5.
    _usage(db, "key_a", SCORED - timedelta(weeks=5, hours=3), 2_000)
    _usage(db, "key_a", SCORED, 50_000)

    with db.connect() as conn:
        (finding,) = robust_z_rule(conn, PARAMS, NOW)
    assert finding.subject == "anthropic:key_a"
    assert "baseline median 0 tokens over 4 weeks" in finding.detail


def test_weeks_before_a_key_was_first_seen_are_not_baseline_points(db) -> None:
    # key_a's first row is two weeks ago, at 09:00. Weeks 3 and 4 predate it,
    # so the baseline has two points, too few to score.
    _usage(db, "key_a", SCORED - timedelta(weeks=2), 500)
    _usage(db, "key_a", SCORED, 50_000)

    assert _subjects(db) == []


def test_the_scored_hour_is_a_utc_hour_whatever_the_time_zone_of_now() -> None:
    # 15:50 in UTC+05:30 is 10:20 UTC, so the last completed hour starts at
    # 09:00 UTC. Truncating in UTC+05:30 would give 08:30 UTC.
    india = timezone(timedelta(hours=5, minutes=30))
    assert last_completed_hour(datetime(2026, 12, 17, 15, 50, tzinfo=india)) == SCORED


def test_a_daily_row_does_not_make_a_key_seen_before_its_first_hour(db) -> None:
    # key_a's first hourly row is three weeks ago at 09:00. A daily row from
    # 00:00 four weeks ago must not make the 09:00 hour four weeks ago a
    # baseline point: the baseline is three weeks, not four.
    four_weeks_ago = SCORED - timedelta(weeks=4)
    _usage(db, "key_a", four_weeks_ago.replace(hour=0), 500, width="1d")
    _history(db, "key_a", 1_000, weeks=3)
    _usage(db, "key_a", SCORED, 50_000)

    with db.connect() as conn:
        (finding,) = robust_z_rule(conn, PARAMS, NOW)
    assert "over 3 weeks" in finding.detail
