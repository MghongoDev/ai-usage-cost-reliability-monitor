"""The budget_projection rule type (#44, ADR-0013).

It spreads the month's billed spend over the time the collected bills cover,
projects that rate over the whole month, and fires when the result passes the
budget. December has 31 days.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Connection, create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.config import settings
from monitor.rules.budget import budget_projection_rule
from monitor.rules.engine import Finding

PARAMS = {"threshold": 1.0, "min_days": 2}
TABLES = "budget, cost_fact, alert_event, collector_run"


def budget(conn: Connection, month: str, usd: float, scope: str = "wrkspc_01") -> None:
    conn.execute(
        text("INSERT INTO budget (scope_id, month, amount_usd) VALUES (:scope, :month, :usd)"),
        {"scope": scope, "month": f"{month}-01", "usd": usd},
    )


def bill(
    conn: Connection,
    day: str,
    usd: float,
    scope: str = "wrkspc_01",
    provider: str = "anthropic",
) -> None:
    conn.execute(
        text(
            "INSERT INTO cost_fact (provider, day, scope_id, line_item, amount_usd)"
            " VALUES (:provider, :day, :scope, 'usage', :usd)"
        ),
        {"provider": provider, "day": day, "scope": scope, "usd": usd},
    )


def at(day: int, hour: int = 0, month: int = 12) -> datetime:
    return datetime(2026, month, day, hour, tzinfo=UTC)


def found(conn: Connection, now: datetime, **params: float) -> list[Finding]:
    return budget_projection_rule(conn, {**PARAMS, **params}, now)


def test_it_fires_when_projected_spend_passes_the_budget(conn) -> None:
    budget(conn, "2026-12", 300)
    for day in range(1, 11):
        bill(conn, f"2026-12-{day:02}", 10)

    # $100 in 10 days is $310 over 31.
    (finding,) = found(conn, at(11))
    assert (finding.subject, finding.provider, finding.scope_id) == (
        "wrkspc_01",
        "anthropic",
        "wrkspc_01",
    )
    assert finding.amount == "$310.00 of $300.00"
    assert "$100.00" in finding.detail


def test_it_stays_quiet_at_or_under_the_budget(conn) -> None:
    budget(conn, "2026-12", 310)
    for day in range(1, 11):
        bill(conn, f"2026-12-{day:02}", 10)

    assert found(conn, at(11)) == []


def test_the_threshold_is_a_share_of_the_budget(conn) -> None:
    budget(conn, "2026-12", 350)
    for day in range(1, 11):
        bill(conn, f"2026-12-{day:02}", 10)

    assert found(conn, at(11)) == []
    assert len(found(conn, at(11), threshold=0.8)) == 1


def test_midnight_does_not_lower_the_projection(conn) -> None:
    """The new day has no bill yet, so it must not count as a day of no spend."""
    budget(conn, "2026-12", 300)
    for day in range(1, 5):
        bill(conn, f"2026-12-{day:02}", 10)

    assert len(found(conn, at(5) - timedelta(minutes=15))) == 1
    assert len(found(conn, at(5) + timedelta(minutes=15))) == 1


def test_spend_past_the_budget_fires_without_waiting_for_two_days(conn) -> None:
    budget(conn, "2026-12", 100)
    bill(conn, "2026-12-01", 100)
    assert found(conn, at(1, 12)) == []

    bill(conn, "2026-12-02", 50)
    (finding,) = found(conn, at(2, 12))
    assert finding.amount == "$150.00 of $100.00"
    assert "already been billed $150.00" in finding.detail


def test_spend_past_the_budget_is_judged_by_the_threshold_too(conn) -> None:
    budget(conn, "2026-12", 100)
    bill(conn, "2026-12-01", 105)

    assert found(conn, at(1, 12), threshold=1.1) == []
    assert len(found(conn, at(1, 12))) == 1


def test_a_projection_waits_for_two_days_of_bills(conn) -> None:
    budget(conn, "2026-12", 1000)
    bill(conn, "2026-11-30", 100)
    bill(conn, "2026-12-01", 100)
    bill(conn, "2026-12-02", 100)

    assert found(conn, at(2, 23)) == []
    assert len(found(conn, at(3))) == 1


def test_days_before_the_first_collected_bill_do_not_count_as_free(conn) -> None:
    """A monitor started on the 16th: $40 over 4 days is $310 a month, not $62."""
    budget(conn, "2026-12", 300)
    for day in range(16, 20):
        bill(conn, f"2026-12-{day}", 10)

    (finding,) = found(conn, at(20))
    assert finding.amount == "$310.00 of $300.00"


def test_each_provider_counts_from_its_own_first_bill(conn) -> None:
    """Anthropic's earlier bills do not make OpenAI's missing days free."""
    budget(conn, "2026-12", 300, scope="proj_01")
    bill(conn, "2026-12-01", 10)
    for day in range(16, 20):
        bill(conn, f"2026-12-{day}", 10, scope="proj_01", provider="openai")

    assert [f.subject for f in found(conn, at(20))] == ["proj_01"]


def test_the_projection_holds_when_bills_stop_arriving(conn) -> None:
    """A stalled collector must not look like a scope that stopped spending."""
    budget(conn, "2026-12", 300)
    for day in range(1, 11):
        bill(conn, f"2026-12-{day:02}", 10)
    for source, success, end in (
        ("anthropic.cost", True, at(11)),
        ("anthropic.cost", False, at(19)),
        ("openai.cost", True, at(19)),
    ):
        conn.execute(
            text(
                "INSERT INTO collector_run (source, window_start, window_end, rows_written,"
                " success, started_at, finished_at)"
                " VALUES (:source, :end, :end, 1, :success, :end, :end)"
            ),
            {"source": source, "success": success, "end": end},
        )

    (finding,) = found(conn, at(20))
    assert finding.amount == "$310.00 of $300.00"


def test_a_budget_applies_until_a_later_one_replaces_it(conn) -> None:
    budget(conn, "2026-10", 300)
    budget(conn, "2027-01", 1000)
    for day in range(1, 11):
        bill(conn, f"2026-12-{day:02}", 10)
        bill(conn, f"2027-01-{day:02}", 10)

    assert len(found(conn, at(11))) == 1
    assert found(conn, datetime(2027, 1, 11, tzinfo=UTC)) == []


def test_other_months_and_scopes_do_not_add_to_the_spend(conn) -> None:
    budget(conn, "2026-10", 300)
    bill(conn, "2026-11-30", 900)
    bill(conn, "2027-01-01", 900)
    bill(conn, "2026-12-05", 900, scope="wrkspc_02")  # has no budget
    bill(conn, "2026-12-05", 10)

    assert found(conn, at(11)) == []


def test_a_budget_that_has_not_started_is_ignored(conn) -> None:
    budget(conn, "2027-01", 1)
    bill(conn, "2026-12-05", 900)

    assert found(conn, at(11)) == []


@pytest.mark.parametrize("params", [{"threshold": 0}, {"min_days": 0}])
def test_params_that_make_no_sense_are_rejected(conn, params: dict[str, float]) -> None:
    with pytest.raises(ValueError, match=next(iter(params))):
        found(conn, at(11), **params)


def test_the_alert_fires_and_resolves_through_the_rules_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cli, "_engine", None)
    monkeypatch.setattr(cli.config.settings, "slack_webhook_url", "")
    engine = create_engine(settings.database_url)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {TABLES}"))
        budget(connection, "2026-12", 300)
        for day in range(1, 11):
            bill(connection, f"2026-12-{day:02}", 10)

    def state_after(start: datetime, cycles: int) -> str | None:
        for cycle in range(cycles):
            monkeypatch.setattr(cli, "_utcnow", lambda c=cycle: start + timedelta(minutes=15 * c))
            CliRunner().invoke(cli.app, ["rules"])
        with engine.connect() as connection:
            return connection.execute(
                text("SELECT state FROM alert_event WHERE rule_id = 'budget.projection'")
            ).scalar_one_or_none()

    fired = state_after(at(11), 2)
    resolved = state_after(datetime(2027, 1, 1, tzinfo=UTC), 4)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {TABLES}"))
    engine.dispose()

    assert (fired, resolved) == ("firing", "resolved")
