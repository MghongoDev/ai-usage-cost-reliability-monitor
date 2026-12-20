"""The seed-prices command loads the researched prices into price_table (#37, ADR-0005).

Probe spend is estimated from price_table, which nothing filled outside the
tests. The command is idempotent: running it again leaves the same rows and
restores any researched price that was changed in the database.
"""

from decimal import Decimal

import pytest
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.collectors.cost import seed_price_table
from monitor.config import settings


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cli, "_engine", None)
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE price_table"))
    yield engine
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE price_table"))
    engine.dispose()


def _price(db, model: str, token_class: str) -> Decimal:
    with db.connect() as conn:
        value: Decimal = conn.execute(
            text(
                "SELECT usd_per_million FROM price_table "
                "WHERE model = :model AND token_class = :token_class"
            ),
            {"model": model, "token_class": token_class},
        ).scalar_one()
    return value


def test_seed_prices_loads_every_researched_row(db) -> None:
    result = CliRunner().invoke(cli.app, ["seed-prices"])

    assert result.exit_code == 0, result.output
    with db.connect() as conn:
        count = conn.execute(text("SELECT count(*) FROM price_table")).scalar_one()
    assert count == len(seed_price_table())
    # docs/api-notes-anthropic.md: Haiku 5.5 output is $0.50 per million tokens
    # for prompts up to 100k tokens.
    assert _price(db, "claude-haiku-5-5", "output") == Decimal("0.50")


def test_seed_prices_twice_leaves_the_same_rows(db) -> None:
    runner = CliRunner()
    runner.invoke(cli.app, ["seed-prices"])
    with db.connect() as conn:
        first = conn.execute(text("SELECT * FROM price_table ORDER BY 1, 2, 3")).fetchall()
    result = runner.invoke(cli.app, ["seed-prices"])
    assert result.exit_code == 0, result.output
    with db.connect() as conn:
        second = conn.execute(text("SELECT * FROM price_table ORDER BY 1, 2, 3")).fetchall()
    assert second == first


def test_seed_prices_restores_a_changed_price(db) -> None:
    runner = CliRunner()
    runner.invoke(cli.app, ["seed-prices"])
    with db.begin() as conn:
        conn.execute(
            text(
                "UPDATE price_table SET usd_per_million = 999 "
                "WHERE model = 'gpt-4o-mini' AND token_class = 'output'"
            )
        )
    runner.invoke(cli.app, ["seed-prices"])
    # docs/api-notes-openai.md: gpt-4o-mini output is $0.60 per million tokens.
    assert _price(db, "gpt-4o-mini", "output") == Decimal("0.60")


def test_every_price_covers_the_backtests_history(db) -> None:
    """The backtest runs over usage from 1 September 2026 (#46, ADR-0013).

    Usage on a day before a model's price takes effect is unpriced, so an
    earlier start date would hide the cost of the backtest's first weeks.
    """
    CliRunner().invoke(cli.app, ["seed-prices"])

    with db.connect() as conn:
        late = conn.execute(
            text(
                "SELECT provider, model, token_class FROM price_table"
                " GROUP BY 1, 2, 3 HAVING min(effective_from) > DATE '2026-09-01'"
            )
        ).fetchall()
    assert late == []
