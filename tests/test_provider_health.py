"""provider_health(as_of, lookback): a provider's health from its probes (#45, ADR-0014).

Server errors, overload, timeouts and network failures count as down. A rate
limit, a rejected key or a bad request says nothing about the provider, so it
counts as unknown, as an hour with no probe does.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Connection, text

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def probe(
    conn: Connection,
    outcome: str,
    minutes_ago: float = 5,
    provider: str = "anthropic",
    latency_ms: int = 100,
) -> None:
    conn.execute(
        text(
            "INSERT INTO probe_result (provider, probed_at, outcome, latency_ms, attempt_count)"
            " VALUES (:provider, :at, :outcome, :latency_ms, 1)"
        ),
        {
            "provider": provider,
            "at": NOW - timedelta(minutes=minutes_ago),
            "outcome": outcome,
            "latency_ms": latency_ms,
        },
    )


def health(conn: Connection, lookback: str = "1h", provider: str = "anthropic") -> dict[str, Any]:
    rows = conn.execute(
        text(
            "SELECT * FROM provider_health(:now, CAST(:lookback AS interval))"
            " WHERE provider = :provider"
        ),
        {"now": NOW, "lookback": lookback, "provider": provider},
    ).mappings()
    return dict(rows.one())


def test_availability_is_the_share_of_probes_that_were_answered(conn) -> None:
    for outcome in ("ok", "ok", "ok", "server_error"):
        probe(conn, outcome)

    found = health(conn)

    assert (found["up"], found["down"], found["availability_pct"]) == (3, 1, 75)
    assert found["unknown_pct"] == 0


@pytest.mark.parametrize("lookback", ["1h", "24h", "30d"])
def test_a_provider_with_no_probes_is_unknown_not_available(conn, lookback: str) -> None:
    found = health(conn, lookback)

    assert (found["availability_pct"], found["burn_rate"], found["p50_ms"]) == (None, None, None)
    assert (found["up"], found["down"], found["unknown_pct"]) == (0, 0, 100)


def test_hours_without_a_probe_are_unknown_and_do_not_raise_availability(conn) -> None:
    """Probes in 6 of 24 hours, half of them down: 50% available, 75% unknown."""
    for hour in range(6):
        probe(conn, "ok" if hour % 2 else "timeout", minutes_ago=60 * hour + 30)

    found = health(conn, "24h")

    assert (found["availability_pct"], found["unknown_pct"]) == (50, 75)


@pytest.mark.parametrize("outcome", ["server_error", "overloaded", "timeout", "network"])
def test_a_provider_failure_counts_as_down(conn, outcome: str) -> None:
    probe(conn, outcome)

    assert health(conn)["availability_pct"] == 0


@pytest.mark.parametrize("outcome", ["rate_limited", "auth_error", "bad_request"])
def test_a_failure_on_our_side_is_unknown_and_still_in_the_error_mix(conn, outcome: str) -> None:
    probe(conn, outcome)
    alone = health(conn)
    assert (alone["availability_pct"], alone["unknown_pct"]) == (None, 100)

    probe(conn, "ok")
    probe(conn, "server_error")
    found = health(conn)
    assert (found["availability_pct"], found["unknown_pct"]) == (50, 0)
    assert found["outcomes"] == {outcome: 1, "ok": 1, "server_error": 1}


def test_burn_rate_is_the_error_rate_over_the_one_percent_budget(conn) -> None:
    for number in range(50):
        probe(conn, "server_error" if number == 0 else "ok")

    # 1 down in 50 is an error rate of 2%, twice the budget.
    assert health(conn)["burn_rate"] == 2


def test_latency_percentiles_leave_out_failed_probes(conn) -> None:
    for latency in range(1, 102):
        probe(conn, "ok", latency_ms=latency)
    probe(conn, "timeout", latency_ms=30_000)

    found = health(conn)

    assert (found["p50_ms"], found["p95_ms"], found["p99_ms"]) == (51, 96, 100)


def test_only_probes_inside_the_window_count(conn) -> None:
    probe(conn, "ok", minutes_ago=0)
    probe(conn, "ok", minutes_ago=59)
    probe(conn, "timeout", minutes_ago=60)
    probe(conn, "timeout", minutes_ago=-1)

    assert (health(conn)["up"], health(conn)["down"]) == (2, 0)
    assert health(conn, "24h")["down"] == 1


def test_each_provider_is_measured_on_its_own(conn) -> None:
    probe(conn, "ok")
    probe(conn, "timeout", provider="openai")

    assert health(conn)["availability_pct"] == 100
    assert health(conn, provider="openai")["availability_pct"] == 0


def test_a_day_is_24_hours_in_any_session_time_zone(conn) -> None:
    """New York's clocks went back on 1 November 2026, so that local day had 25 hours."""
    conn.execute(text("SET LOCAL TIME ZONE 'America/New_York'"))
    conn.execute(
        text(
            "INSERT INTO probe_result (provider, probed_at, outcome, attempt_count) VALUES"
            " ('openai', timestamptz '2026-11-01 12:00Z' - interval '24.5 hours', 'timeout', 1)"
        )
    )

    down = conn.execute(
        text("SELECT sum(down) FROM provider_health('2026-11-01 12:00Z', interval '1 day')")
    ).scalar_one()
    assert down == 0


def test_the_unused_sloe_metric_table_is_gone(conn) -> None:
    assert conn.execute(text("SELECT to_regclass('sloe_metric')")).scalar_one() is None
