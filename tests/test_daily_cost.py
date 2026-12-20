"""The daily_cost and daily_reconciliation views (#44, ADR-0013).

daily_cost prices each day's usage at that day's prices. daily_reconciliation
sets each scope's estimate beside its bill for the same day.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

import pytest
from sqlalchemy import Connection, create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.config import settings

CLASSES = ("input_uncached", "input_cached", "cache_creation", "output")
TABLES = "usage_fact, cost_fact, price_table, key_inventory, collector_run, raw_payload"


@pytest.fixture()
def conn():
    """A connection whose writes are rolled back."""
    engine = create_engine(settings.database_url)
    with engine.connect() as connection:
        connection.execute(text(f"TRUNCATE {TABLES}"))
        yield connection
        connection.rollback()
    engine.dispose()


def add_price(
    conn: Connection,
    usd: float,
    starts: str,
    ends: str | None = None,
    classes: tuple[str, ...] = CLASSES,
) -> None:
    """One price in USD per million tokens, the same for every class given."""
    for token_class in classes:
        conn.execute(
            text(
                "INSERT INTO price_table (provider, model, token_class, usd_per_million,"
                " effective_from, effective_to)"
                " VALUES ('anthropic', 'model-a', :token_class, :usd, :starts, :ends)"
            ),
            {"token_class": token_class, "usd": usd, "starts": starts, "ends": ends},
        )


def add_usage(
    conn: Connection,
    at: str,
    *,
    model: str = "model-a",
    scope: str | None = "wrkspc_01",
    key: str | None = "apikey_01",
) -> None:
    """A million tokens, split over all four classes."""
    conn.execute(
        text(
            "INSERT INTO usage_fact (provider, bucket_start, bucket_width, scope_id, api_key_id,"
            " model, input_uncached, input_cached, cache_creation, output_tokens)"
            " VALUES ('anthropic', :at, '1h', :scope, :key, :model, 400000, 300000, 200000, 100000)"
        ),
        {"at": at, "scope": scope, "key": key, "model": model},
    )


def add_bill(conn: Connection, day: str, usd: float, scope: str | None = "wrkspc_01") -> None:
    conn.execute(
        text(
            "INSERT INTO cost_fact (provider, day, scope_id, line_item, amount_usd)"
            " VALUES ('anthropic', :day, :scope, 'usage', :usd)"
        ),
        {"day": day, "scope": scope, "usd": usd},
    )


def costs(conn: Connection) -> dict[date, float | None]:
    found = conn.execute(text("SELECT day, estimated_usd FROM daily_cost ORDER BY day"))
    return {
        row.day: None if row.estimated_usd is None else float(row.estimated_usd) for row in found
    }


def reconciled(conn: Connection) -> list[dict[str, Any]]:
    found = conn.execute(text("SELECT * FROM daily_reconciliation ORDER BY day, scope_id"))
    return [dict(row) for row in found.mappings()]


def test_usage_is_priced_at_the_rate_of_its_own_day(conn) -> None:
    """The older price has no end date, and the newer, lower one replaces it."""
    add_price(conn, 8, "2026-11-01")
    add_price(conn, 2, "2026-12-10")
    add_usage(conn, "2026-12-09T23:00:00Z")
    add_usage(conn, "2026-12-10T00:00:00Z")

    assert costs(conn) == {date(2026, 12, 9): 8.0, date(2026, 12, 10): 2.0}


def test_usage_outside_every_price_period_is_unpriced(conn) -> None:
    add_price(conn, 8, "2026-12-05", "2026-12-10")
    for day in ("04", "05", "09", "10"):
        add_usage(conn, f"2026-12-{day}T12:00:00Z")

    assert list(costs(conn).values()) == [None, 8.0, 8.0, None]


def test_each_token_class_has_its_own_price(conn) -> None:
    for usd, token_class in zip((1, 10, 100, 1000), CLASSES, strict=True):
        add_price(conn, usd, "2026-11-01", classes=(token_class,))
    add_usage(conn, "2026-12-09T12:00:00Z")

    # 0.4 M at $1, 0.3 M at $10, 0.2 M at $100 and 0.1 M at $1000
    assert list(costs(conn).values()) == [pytest.approx(0.4 + 3 + 20 + 100)]


def test_a_model_without_every_price_is_unpriced_and_stays_listed(conn) -> None:
    add_price(conn, 8, "2026-11-01", classes=CLASSES[:3])
    add_usage(conn, "2026-12-09T12:00:00Z")

    (row,) = conn.execute(text("SELECT * FROM daily_cost")).mappings()
    assert (row["model"], row["estimated_usd"], row["unpriced"]) == ("model-a", None, True)
    assert row["tokens"] == 1_000_000


def test_a_day_is_a_utc_day_whatever_the_session_time_zone(conn) -> None:
    conn.execute(text("SET LOCAL TIME ZONE 'Pacific/Kiritimati'"))  # UTC+14
    add_price(conn, 8, "2026-11-01")
    add_usage(conn, "2026-12-09T23:00:00Z")

    assert list(costs(conn)) == [date(2026, 12, 9)]


def test_reconciliation_compares_one_scope_and_day(conn) -> None:
    add_price(conn, 8, "2026-11-01")
    add_usage(conn, "2026-12-09T10:00:00Z", key="apikey_01")
    add_usage(conn, "2026-12-09T11:00:00Z", key="apikey_02")
    add_bill(conn, "2026-12-09", 20)

    (row,) = reconciled(conn)
    assert (row["estimated_usd"], row["billed_usd"]) == (16, 20)
    assert row["recon_error_pct"] == pytest.approx(20)
    assert row["unpriced_tokens"] == 0


def test_unpriced_usage_shows_beside_the_bill(conn) -> None:
    add_price(conn, 8, "2026-11-01")
    add_usage(conn, "2026-12-09T10:00:00Z")
    add_usage(conn, "2026-12-09T10:00:00Z", model="model-nobody-priced")
    add_usage(conn, "2026-12-10T10:00:00Z", model="model-nobody-priced")
    add_bill(conn, "2026-12-09", 10)

    partly, wholly = reconciled(conn)
    assert (partly["estimated_usd"], partly["unpriced_tokens"]) == (8, 1_000_000)
    assert (wholly["estimated_usd"], wholly["unpriced_tokens"]) == (None, 1_000_000)
    assert wholly["recon_error_pct"] is None


def test_a_bill_with_no_usage_keeps_its_provider_scope_and_day(conn) -> None:
    add_bill(conn, "2026-12-09", 10)

    (row,) = reconciled(conn)
    assert (row["provider"], row["scope_id"], row["day"]) == (
        "anthropic",
        "wrkspc_01",
        date(2026, 12, 9),
    )
    assert (row["estimated_usd"], row["recon_error_pct"]) == (None, None)


def test_usage_and_a_bill_without_a_scope_meet_on_one_row(conn) -> None:
    add_price(conn, 8, "2026-11-01")
    add_usage(conn, "2026-12-09T10:00:00Z", scope=None)
    add_bill(conn, "2026-12-09", 8, scope=None)

    (row,) = reconciled(conn)
    assert (row["scope_id"], row["recon_error_pct"]) == (None, 0)


def test_a_collected_day_reconciles_except_for_one_hour_cache_writes(
    collect_at: Callable[[datetime], None],
) -> None:
    """Anthropic bills those at a rate price_table does not hold; OpenAI has none."""
    engine = create_engine(settings.database_url)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {TABLES}"))
    assert CliRunner().invoke(cli.app, ["seed-prices"]).exit_code == 0
    collect_at(datetime(2026, 12, 16, 16, 40, tzinfo=UTC))
    with engine.connect() as connection:
        found = reconciled(connection)
    engine.dispose()

    assert {row["day"].day for row in found} == {14, 15, 16}
    for row in found:
        assert row["unpriced_tokens"] == 0
        if row["provider"] == "openai":
            assert row["recon_error_pct"] == pytest.approx(0, abs=0.01)
        else:
            assert 0.1 < row["recon_error_pct"] < 5
