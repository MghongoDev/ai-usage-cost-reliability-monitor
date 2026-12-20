"""Probes stop for the day once their estimated spend reaches the cap (#37, ADR-0005).

Today's probe spend is the tokens stored in probe_result since UTC midnight,
priced from price_table. At or above PROBE_DAILY_CAP_USD, `probe` sends
nothing and records each skipped provider in probe_skip. A probe model with
no price fails closed: that provider is skipped with reason 'unpriced'.

Expected spends are worked out by hand from docs/api-notes-*.md:
claude-haiku-5-5 costs $0.10 per million input tokens and $0.50 per million
output tokens.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.config import settings

NOW = datetime(2026, 12, 16, 15, 0, tzinfo=UTC)
TABLES = "probe_result, probe_skip, price_table"


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cli, "_engine", None)
    monkeypatch.setattr(cli, "_utcnow", lambda: NOW)
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES}"))
    assert CliRunner().invoke(cli.app, ["seed-prices"]).exit_code == 0
    yield engine
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES}"))
    engine.dispose()


class CountingRunner:
    """Stands in for ProbeRunner and records which providers were probed."""

    probed: list[str] = []

    def __init__(self, provider: str, **_: Any) -> None:
        self.provider = provider

    def probe_once(self) -> dict[str, Any]:
        CountingRunner.probed.append(self.provider)
        return {"outcome": "ok", "latency_ms": 1, "status_code": 200}


@pytest.fixture()
def runner(monkeypatch: pytest.MonkeyPatch) -> type[CountingRunner]:
    CountingRunner.probed = []
    monkeypatch.setattr(cli.probe_runner, "ProbeRunner", CountingRunner)
    return CountingRunner


def _past_probe(db, at: datetime, input_tokens: int, output_tokens: int) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO probe_result (provider, probed_at, outcome, model, "
                "input_tokens, output_tokens, attempt_count) "
                "VALUES ('anthropic', :at, 'ok', 'claude-haiku-5-5', :i, :o, 1)"
            ),
            {"at": at, "i": input_tokens, "o": output_tokens},
        )


def _skips(db) -> list[Any]:
    with db.connect() as conn:
        return conn.execute(
            text("SELECT provider, reason, spent_usd, cap_usd FROM probe_skip ORDER BY provider")
        ).fetchall()


def test_probes_run_while_spend_is_under_the_cap(db, runner, monkeypatch) -> None:
    monkeypatch.setattr(cli.config.settings, "probe_daily_cap_usd", 0.50)
    # 1000 input + 100 output tokens: $0.0001 + $0.00005 = $0.00015.
    _past_probe(db, NOW - timedelta(hours=1), 1000, 100)

    result = CliRunner().invoke(cli.app, ["probe"])

    assert result.exit_code == 0, result.output
    assert runner.probed == ["anthropic", "openai"]
    assert _skips(db) == []


def test_probes_stop_once_todays_spend_reaches_the_cap(db, runner, monkeypatch) -> None:
    monkeypatch.setattr(cli.config.settings, "probe_daily_cap_usd", 0.00015)
    # Exactly the cap: $0.00015, as above.
    _past_probe(db, NOW - timedelta(hours=1), 1000, 100)

    result = CliRunner().invoke(cli.app, ["probe"])

    assert result.exit_code == 0, result.output
    assert runner.probed == []
    assert [tuple(s) for s in _skips(db)] == [
        ("anthropic", "spend_cap", Decimal("0.000150"), Decimal("0.000150")),
        ("openai", "spend_cap", Decimal("0.000150"), Decimal("0.000150")),
    ]
    assert "anthropic: skipped (spend_cap; spent 0.000150 of 0.000150 USD today)" in result.output


def test_yesterdays_spend_does_not_count(db, runner, monkeypatch) -> None:
    monkeypatch.setattr(cli.config.settings, "probe_daily_cap_usd", 0.00015)
    # Just before UTC midnight today.
    _past_probe(db, datetime(2026, 12, 15, 23, 59, tzinfo=UTC), 1000, 100)

    CliRunner().invoke(cli.app, ["probe"])

    assert runner.probed == ["anthropic", "openai"]


def test_an_unpriced_probe_model_is_skipped(db, runner, monkeypatch) -> None:
    monkeypatch.setattr(cli.config.settings, "openai_probe_model", "gpt-unpriced")

    CliRunner().invoke(cli.app, ["probe"])

    assert runner.probed == ["anthropic"]
    assert [(s.provider, s.reason) for s in _skips(db)] == [("openai", "unpriced")]


def test_prices_are_chosen_by_the_utc_date_whatever_the_session_time_zone(db) -> None:
    # Haiku 5.5 doubles its prices from 2026-12-17 (UTC). NOW is 15:00 UTC on
    # 2026-12-16, which is already 2026-12-17 in UTC+14.
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO price_table "
                "(provider, model, token_class, usd_per_million, effective_from) VALUES "
                "('anthropic', 'claude-haiku-5-5', 'input_uncached', 0.20, '2026-12-17'), "
                "('anthropic', 'claude-haiku-5-5', 'output', 1.00, '2026-12-17')"
            )
        )
        conn.execute(
            text(
                "UPDATE price_table SET effective_to = '2026-12-17' "
                "WHERE model = 'claude-haiku-5-5' AND effective_from < '2026-12-17'"
            )
        )
    _past_probe(db, NOW - timedelta(hours=1), 1000, 100)

    with db.connect() as conn:
        conn.execute(text("SET TIME ZONE 'Pacific/Kiritimati'"))
        spent = cli.probe_budget.spend_today(conn, NOW)

    # Old prices: 1000 x $0.10/M + 100 x $0.50/M = $0.00015.
    assert spent == Decimal("0.00015")


def test_a_newer_price_replaces_the_older_one_instead_of_adding_to_it(db) -> None:
    """The older price has no end date, as seed-prices leaves it (#44, ADR-0013)."""
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO price_table"
                " (provider, model, token_class, usd_per_million, effective_from)"
                " VALUES ('anthropic', 'claude-haiku-5-5', 'input_uncached', 3, :day),"
                " ('anthropic', 'claude-haiku-5-5', 'output', 5, :day)"
            ),
            {"day": NOW.date()},
        )
    _past_probe(db, NOW - timedelta(hours=1), 1_000_000, 1_000_000)

    with db.connect() as conn:
        assert cli.probe_budget.spend_today(conn, NOW) == 8
