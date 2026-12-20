"""Grafana's database role can read the monitor's tables and change nothing (#43, ADR-0012).

The migration creates the role. These tests act as it with SET ROLE.
"""

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

from monitor.config import settings

ROLE = "grafana_reader"


@pytest.fixture()
def db():
    engine = create_engine(settings.database_url)
    yield engine
    engine.dispose()


@pytest.fixture()
def reader(db):
    """A connection that acts as Grafana's role; its work is rolled back."""
    with db.connect() as conn:
        conn.execute(text(f"SET ROLE {ROLE}"))
        yield conn
        conn.rollback()


@pytest.mark.parametrize(
    "table",
    ["usage_fact", "cost_fact", "key_inventory", "price_table", "probe_result", "alert_event"],
)
def test_the_reader_can_read_the_tables_dashboards_need(reader, table: str) -> None:
    reader.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO budget (scope_id, month, amount_usd) VALUES ('s', '2026-12-01', 1)",
        "UPDATE price_table SET usd_per_million = 0",
        "DELETE FROM alert_event",
        "TRUNCATE usage_fact",
        "DROP TABLE cost_fact",
        "CREATE TABLE planted (id int)",
    ],
)
def test_the_reader_cannot_write(reader, statement: str) -> None:
    with pytest.raises(ProgrammingError, match="permission denied|must be owner"):
        reader.execute(text(statement))


def test_the_reader_cannot_read_raw_payloads(reader) -> None:
    with pytest.raises(ProgrammingError, match="permission denied"):
        reader.execute(text("SELECT count(*) FROM raw_payload"))


def test_the_reader_can_read_a_table_a_later_migration_adds(db) -> None:
    with db.connect() as conn:
        conn.execute(text("CREATE TABLE added_later (id int)"))
        conn.execute(text(f"SET ROLE {ROLE}"))
        assert conn.execute(text("SELECT count(*) FROM added_later")).scalar_one() == 0
        conn.rollback()
