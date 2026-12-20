"""A cycle's rows and alerts follow the clock the commands are given (#62, ADR-0011).

Runs the commands themselves against the simulator with the clock set to
October 2026, as the backtest will, and reads the rows through a separate
connection. Any time the database fills in by itself shows up as today's date.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.collectors.anthropic import AnthropicUsageSource
from monitor.collectors.openai import OpenAIUsageSource
from monitor.config import settings
from monitor.probes.runner import ProbeRunner
from monitor.simulator.app import create_app

THEN = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
TABLES = (
    "usage_fact, cost_fact, key_inventory, collector_run, raw_payload,"
    " probe_result, probe_skip, alert_event"
)

# Every time a cycle records, by the table and column that holds it.
RECORDED_TIMES = (
    ("usage_fact", "fetched_at"),
    ("cost_fact", "fetched_at"),
    ("key_inventory", "fetched_at"),
    ("raw_payload", "fetched_at"),
    ("collector_run", "started_at"),
    ("collector_run", "finished_at"),
    ("probe_result", "probed_at"),
    ("alert_event", "first_fired_at"),
    ("alert_event", "last_evaluated_at"),
)


class Clock:
    """The time every command and the simulator read."""

    def __init__(self) -> None:
        self.now = THEN

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture()
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    simulator = TestClient(create_app(seed=42, scenarios=[], clock=clock))

    def respond(request: httpx.Request) -> httpx.Response:
        reply = simulator.request(
            request.method,
            str(request.url).removeprefix("http://sim"),
            headers=dict(request.headers),
            content=request.content,
        )
        return httpx.Response(reply.status_code, json=reply.json())

    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(cli, "_utcnow", clock)
    monkeypatch.setattr(
        cli.anthropic,
        "AnthropicUsageSource",
        lambda **_: AnthropicUsageSource("http://sim/anthropic", "key", transport=transport),
    )
    monkeypatch.setattr(
        cli.openai,
        "OpenAIUsageSource",
        lambda **_: OpenAIUsageSource("http://sim/openai", "key", transport=transport),
    )
    monkeypatch.setattr(
        cli.probe_runner,
        "ProbeRunner",
        lambda **kwargs: ProbeRunner(
            **{**kwargs, "base_url": f"http://sim/{kwargs['provider']}", "transport": transport}
        ),
    )
    return clock


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cli, "_engine", None)
    monkeypatch.setattr(cli.config.settings, "slack_webhook_url", "")
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES}"))
    assert CliRunner().invoke(cli.app, ["seed-prices"]).exit_code == 0
    yield engine
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES}"))
    engine.dispose()


def run(command: str) -> str:
    result = CliRunner().invoke(cli.app, [command])
    assert result.exit_code == 0, result.output
    return result.output


def test_a_cycle_run_in_october_records_only_october_times(db, clock: Clock) -> None:
    for command in ("collect", "probe", "rules", "prune-raw"):
        run(command)

    with db.connect() as conn:
        recorded = {
            f"{table}.{column}": set(conn.execute(text(f"SELECT {column} FROM {table}")).scalars())
            for table, column in RECORDED_TIMES
        }
        snapshots = set(conn.execute(text("SELECT snapshot_date FROM key_inventory")).scalars())

    assert recorded == {name: {THEN} for name in recorded}
    assert snapshots == {date(2026, 10, 20)}


def test_collecting_again_moves_the_fetch_times_to_the_new_cycle(db, clock: Clock) -> None:
    run("collect")
    clock.now = THEN + timedelta(minutes=15)
    run("collect")

    with db.connect() as conn:
        for table in ("usage_fact", "cost_fact", "key_inventory"):
            latest = conn.execute(text(f"SELECT max(fetched_at) FROM {table}")).scalar_one()
            assert latest == clock.now, table


def test_a_failed_fetch_records_the_cycles_time(
    db, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    refuse = httpx.MockTransport(lambda request: httpx.Response(400, json={}))
    monkeypatch.setattr(
        cli.anthropic,
        "AnthropicUsageSource",
        lambda **_: AnthropicUsageSource("http://sim/anthropic", "key", transport=refuse),
    )

    assert CliRunner().invoke(cli.app, ["collect"]).exit_code != 0

    with db.connect() as conn:
        row = conn.execute(text("SELECT success, started_at, finished_at FROM collector_run")).one()
    assert tuple(row) == (False, THEN, THEN)


def test_the_spend_cap_counts_a_probe_sent_earlier_in_the_same_command(
    db, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def wait(seconds: float) -> None:
        clock.now += timedelta(seconds=10)

    monkeypatch.setattr(cli, "_sleep", wait)
    monkeypatch.setattr(cli.config.settings, "probe_daily_cap_usd", 0.0000001)

    output = run("probe")

    assert "anthropic: ok" in output
    assert "openai: skipped (spend_cap" in output


def alert_state(db, fingerprint: str) -> str | None:
    with db.connect() as conn:
        return conn.execute(
            text("SELECT state FROM alert_event WHERE fingerprint = :f"), {"f": fingerprint}
        ).scalar_one_or_none()


def test_a_collector_goes_stale_by_the_cycles_clock(db, clock: Clock) -> None:
    run("collect")
    run("rules")
    assert alert_state(db, "monitor.collector_stale:anthropic.usage") is None

    clock.now = THEN + timedelta(hours=1)
    run("rules")
    assert alert_state(db, "monitor.collector_stale:anthropic.usage") is None

    clock.now = THEN + timedelta(hours=1, minutes=1)
    run("rules")
    assert alert_state(db, "monitor.collector_stale:anthropic.usage") == "firing"


def test_a_key_first_collected_in_october_is_new_in_october(
    db, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock.now = THEN - timedelta(days=3)
    run("collect")

    listed = AnthropicUsageSource.list_keys

    def list_keys_with_a_new_one(self: AnthropicUsageSource) -> list[dict[str, Any]]:
        keys = listed(self)
        # No creation date, so only the collect that found it says when it appeared.
        return [*keys, {**keys[0], "api_key_id": "apikey_new", "created_at": None}]

    monkeypatch.setattr(AnthropicUsageSource, "list_keys", list_keys_with_a_new_one)
    clock.now = THEN
    run("collect")
    run("rules")

    assert alert_state(db, "inventory.new_entity:key:anthropic:apikey_new") == "firing"
