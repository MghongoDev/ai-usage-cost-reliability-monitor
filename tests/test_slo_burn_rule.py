"""The slo_burn rule type (#45, ADR-0014).

It fires when a provider burns its error budget too fast over the last hour or
the last day. The budget is 1%, so a 25% error rate is a burn rate of 25.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Connection, create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.config import settings
from monitor.rules.engine import Finding
from monitor.rules.slo import slo_burn_rule

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
PARAMS = {
    "fast_window": "1h",
    "fast_burn": 14.4,
    "slow_window": "24h",
    "slow_burn": 3,
    "min_failures": 2,
}


def probes(
    conn: Connection, outcomes: list[str], *, end: datetime = NOW, provider: str = "anthropic"
) -> None:
    """One probe every 15 minutes, the last one a minute before `end`."""
    for number, outcome in enumerate(reversed(outcomes)):
        conn.execute(
            text(
                "INSERT INTO probe_result (provider, probed_at, outcome, attempt_count)"
                " VALUES (:provider, :at, :outcome, 1)"
            ),
            {
                "provider": provider,
                "at": end - timedelta(minutes=1 + 15 * number),
                "outcome": outcome,
            },
        )


def found(conn: Connection, now: datetime = NOW, **params: Any) -> list[Finding]:
    return slo_burn_rule(conn, {**PARAMS, **params}, now)


def test_it_fires_when_the_last_hour_burns_too_fast(conn) -> None:
    """Two failures in a day of 96 probes: 50 over the hour, 2.1 over the day."""
    probes(conn, ["ok"] * 94 + ["server_error", "timeout"])

    (finding,) = found(conn)

    assert (finding.subject, finding.provider) == ("anthropic", "anthropic")
    assert "50.0 times the allowed rate over the last 1h (2 of 4 probes failed)" in finding.detail
    assert "24h" not in finding.detail
    assert finding.amount == "50.0x over 1h"


def test_it_fires_when_the_last_day_burns_too_fast(conn) -> None:
    """Three failures hours ago: none in the last hour, 3.1 over the day."""
    probes(conn, ["server_error"] * 3 + ["ok"] * 93)

    (finding,) = found(conn)

    assert "3.1 times the allowed rate over the last 24h (3 of 96 probes failed)" in finding.detail
    assert finding.amount == "3.1x over 24h"


def test_both_windows_share_one_finding(conn) -> None:
    probes(conn, ["ok"] * 89 + ["server_error"] * 7)

    (finding,) = found(conn)

    assert finding.amount == "100.0x over 1h, 7.3x over 24h"


def test_one_failed_probe_does_not_fire(conn) -> None:
    """One of four is a burn rate of 25, over the limit, but it is one lost request."""
    probes(conn, ["ok", "ok", "ok", "timeout"])

    assert found(conn) == []
    assert len(found(conn, min_failures=1)) == 1


def test_a_burn_rate_at_the_limit_does_not_fire(conn) -> None:
    probes(conn, ["server_error"] * 2 + ["ok"] * 2)

    assert found(conn, fast_burn=50, slow_burn=50) == []
    assert len(found(conn, fast_burn=49.9, slow_burn=50)) == 1


@pytest.mark.parametrize("outcome", ["rate_limited", "auth_error", "bad_request"])
def test_failures_on_our_side_do_not_fire(conn, outcome: str) -> None:
    probes(conn, ["ok"] * 50 + [outcome] * 20)

    assert found(conn) == []


def test_no_probes_at_all_does_not_fire(conn) -> None:
    assert found(conn) == []


def test_each_provider_is_judged_on_its_own(conn) -> None:
    probes(conn, ["ok"] * 8)
    probes(conn, ["ok"] * 4 + ["network"] * 4, provider="openai")

    assert [f.subject for f in found(conn)] == ["openai"]


@pytest.mark.parametrize("param", ["fast_burn", "slow_burn", "min_failures"])
def test_params_that_make_no_sense_are_rejected(conn, param: str) -> None:
    with pytest.raises(ValueError, match=param):
        found(conn, **{param: 0})


def test_the_alert_fires_and_resolves_through_the_rules_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A one-hour outage. The alert clears a day later, when the slow window has moved on."""
    monkeypatch.setattr(cli, "_engine", None)
    monkeypatch.setattr(cli.config.settings, "slack_webhook_url", "")
    engine = create_engine(settings.database_url)
    with engine.begin() as connection:
        connection.execute(text("TRUNCATE probe_result, alert_event"))
        probes(
            connection,
            ["ok"] * 96 + ["server_error"] * 4 + ["ok"] * 100,
            end=NOW + timedelta(hours=26),
        )

    def state_at(moment: datetime) -> str | None:
        monkeypatch.setattr(cli, "_utcnow", lambda: moment)
        CliRunner().invoke(cli.app, ["rules"])
        with engine.connect() as connection:
            return connection.execute(
                text("SELECT state FROM alert_event WHERE rule_id = 'slo.burn'")
            ).scalar_one_or_none()

    # The outage runs from 12:00 to 13:00, with probes at :14, :29, :44 and :59.
    states = [
        state_at(NOW + wait)
        for wait in (
            timedelta(minutes=15),
            timedelta(minutes=30),
            timedelta(hours=3),
            timedelta(hours=25),
            timedelta(hours=25, minutes=15),
        )
    ]
    with engine.begin() as connection:
        connection.execute(text("TRUNCATE probe_result, alert_event"))
    engine.dispose()

    assert states == [None, "firing", "firing", "firing", "resolved"]
