"""`monitor check-cycle` fails when a cycle left no data behind (#48).

CI runs it after a cycle, so a command that exits 0 and writes nothing fails.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.config import settings

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
TABLES = "usage_fact, cost_fact, probe_result"


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    """A committed, empty database on a fixed clock."""
    monkeypatch.setattr(cli, "_utcnow", lambda: NOW)
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES}"))
    yield engine
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES}"))


def write_cycle(
    engine: Engine,
    provider: str,
    *,
    at: datetime = NOW,
    outcome: str = "ok",
    skip: str = "",
) -> None:
    """The rows one cycle leaves for a provider, without those named in *skip*."""
    statements = {
        "usage": "INSERT INTO usage_fact (provider, bucket_start, bucket_width,"
        " output_tokens, fetched_at) VALUES (:provider, :at, '1h', 1, :at)",
        "cost": "INSERT INTO cost_fact (provider, day, scope_id, line_item, amount_usd,"
        " fetched_at) VALUES (:provider, CAST(:at AS date), 's', 'l', 1, :at)",
        "probe": "INSERT INTO probe_result (provider, probed_at, outcome, attempt_count)"
        " VALUES (:provider, :at, :outcome, 1)",
    }
    with engine.begin() as conn:
        for name, statement in statements.items():
            if name != skip:
                params = {"provider": provider, "at": at}
                if name == "probe":
                    params["outcome"] = outcome
                conn.execute(text(statement), params)


def check():
    return CliRunner().invoke(cli.app, ["check-cycle"])


def test_a_cycle_that_wrote_everything_passes(engine: Engine) -> None:
    write_cycle(engine, "anthropic")
    write_cycle(engine, "openai", at=NOW - timedelta(minutes=59))

    result = check()

    assert result.exit_code == 0, result.output
    assert "[check-cycle] ok" in result.output


def test_an_empty_database_names_everything_that_is_missing(engine: Engine) -> None:
    result = check()

    assert result.exit_code == 1
    for provider in ("anthropic", "openai"):
        for kind in ("usage rows", "cost rows", "successful probe"):
            assert f"{provider}: no {kind} in the last hour" in result.output


@pytest.mark.parametrize(
    ("skip", "kind"),
    [("usage", "usage rows"), ("cost", "cost rows"), ("probe", "successful probe")],
)
def test_one_missing_kind_for_one_provider_fails(engine: Engine, skip: str, kind: str) -> None:
    write_cycle(engine, "anthropic")
    write_cycle(engine, "openai", skip=skip)

    result = check()

    assert result.exit_code == 1
    assert f"openai: no {kind} in the last hour" in result.output
    assert "anthropic:" not in result.output


def test_a_failed_probe_does_not_count(engine: Engine) -> None:
    write_cycle(engine, "anthropic")
    write_cycle(engine, "openai", outcome="server_error")

    result = check()

    assert result.exit_code == 1
    assert "openai: no successful probe in the last hour" in result.output


def test_rows_from_an_earlier_cycle_do_not_count(engine: Engine) -> None:
    for provider in ("anthropic", "openai"):
        write_cycle(engine, provider, at=NOW - timedelta(minutes=61))

    assert check().exit_code == 1
