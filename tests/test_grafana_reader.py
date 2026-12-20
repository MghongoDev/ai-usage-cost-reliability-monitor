"""Grafana's database role can read the monitor's tables and change nothing (#43, ADR-0012).

The migration creates the role. These tests act as it with SET ROLE, and the
password tests log in as it, the way Grafana does.
"""

import pytest
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from typer.testing import CliRunner

import monitor.cli as cli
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


@pytest.fixture()
def keep_password(db):
    """Put the role's password back. Every database in the cluster shares the role,
    so a test that left its own would lock out a running Grafana."""
    with db.connect() as conn:
        stored = conn.execute(
            text("SELECT rolpassword FROM pg_authid WHERE rolname = :role"), {"role": ROLE}
        ).scalar_one()
    yield
    # ALTER ROLE takes no parameters. A stored hash has no quotes in it.
    value = f"'{stored}'" if stored else "NULL"
    with db.begin() as conn:
        conn.exec_driver_sql(f"ALTER ROLE {ROLE} PASSWORD {value}")


def log_in(password: str) -> str:
    url = make_url(settings.database_url).set(username=ROLE, password=password)
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return conn.execute(text("SELECT current_user")).scalar_one()
    finally:
        engine.dispose()


def test_set_grafana_password_lets_the_reader_log_in(
    db, keep_password, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "_engine", None)
    # A quote and a percent sign would break a password pasted into the SQL.
    password = "it's 100% secret"
    monkeypatch.setattr(cli.config.settings, "grafana_db_password", password)

    result = CliRunner().invoke(cli.app, ["set-grafana-password"])

    assert result.exit_code == 0, result.output
    assert password not in result.output
    assert log_in(password) == ROLE
    with pytest.raises(OperationalError):
        log_in("wrong")


def test_a_local_database_gets_the_local_password(
    db, keep_password, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "_engine", None)
    monkeypatch.setattr(cli.config.settings, "grafana_db_password", "")

    result = CliRunner().invoke(cli.app, ["set-grafana-password"])

    assert result.exit_code == 0, result.output
    assert log_in("grafana") == ROLE


def test_a_remote_database_needs_a_password_to_be_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.config.settings, "grafana_db_password", "")
    monkeypatch.setattr(
        cli.config.settings, "database_url", "postgresql://u:p@db.example.com/monitor"
    )

    result = CliRunner().invoke(cli.app, ["set-grafana-password"])

    assert result.exit_code == 1
    assert "GRAFANA_DB_PASSWORD" in result.output
