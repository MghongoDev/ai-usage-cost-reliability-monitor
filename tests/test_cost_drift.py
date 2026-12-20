"""A cost fetch makes provider schema drift visible, as a usage fetch does (#54).

`collect` runs against the simulator through a transport that adds one field
the normalizer does not know to every cost result, and counts how many it
added. The test reads the result through a separate connection: the cost
fetch's collector_run row, its raw_payload pages, and the warning.
"""

import logging
from datetime import UTC, datetime, timedelta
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
from monitor.simulator.app import create_app

NOW = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)
TABLES = "usage_fact, cost_fact, key_inventory, collector_run, raw_payload"
SOURCES = {"anthropic": AnthropicUsageSource, "openai": OpenAIUsageSource}


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cli, "_engine", None)
    monkeypatch.setattr(cli, "_utcnow", lambda: NOW)
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} CASCADE"))
    yield engine
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} CASCADE"))
    engine.dispose()


class DriftingSimulator:
    """Forwards to the simulator and adds an unknown field to each cost result."""

    def __init__(self, cost_endpoint: str) -> None:
        self.sim = TestClient(create_app())
        self.cost_endpoint = cost_endpoint
        self.added = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        resp = self.sim.request(
            request.method,
            request.url.path,
            params=list(request.url.params.multi_items()),
            headers=dict(request.headers),
        )
        body = resp.json()
        if request.url.path.endswith(self.cost_endpoint):
            for bucket in body["data"]:
                for result in bucket["results"]:
                    result["billing_region"] = "eu"
                    self.added += 1
        return httpx.Response(resp.status_code, json=body, request=request)


def wire(monkeypatch: pytest.MonkeyPatch, provider: str) -> DriftingSimulator:
    source_cls = SOURCES[provider]
    drifting = DriftingSimulator(source_cls.cost_endpoint)
    monkeypatch.setattr(
        getattr(cli, provider),
        source_cls.__name__,
        lambda **_: source_cls(
            base_url=f"http://sim/{provider}",
            admin_key="test-key",
            transport=httpx.MockTransport(drifting),
        ),
    )
    return drifting


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_a_cost_fetch_records_its_unknown_field_count(
    db, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    drifting = wire(monkeypatch, provider)

    result = CliRunner().invoke(cli.app, ["collect", "--provider", provider])

    assert result.exit_code == 0, result.output
    assert drifting.added > 0
    with db.connect() as conn:
        run = conn.execute(
            text(
                "SELECT rows_written, unknown_fields, success, window_start, window_end"
                " FROM collector_run WHERE source = :source"
            ),
            {"source": f"{provider}.cost"},
        ).one()
        cost_rows = conn.execute(text("SELECT count(*) FROM cost_fact")).scalar_one()
    assert run.unknown_fields == drifting.added
    assert run.success is True
    assert run.rows_written == cost_rows > 0
    midnight = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    assert (run.window_start, run.window_end) == (midnight - timedelta(days=2), NOW)


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_a_cost_fetch_with_unknown_fields_warns_naming_the_endpoint(
    db, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, provider: str
) -> None:
    wire(monkeypatch, provider)

    with caplog.at_level(logging.WARNING):
        CliRunner().invoke(cli.app, ["collect", "--provider", provider])

    endpoint = SOURCES[provider].cost_endpoint
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(provider in w and endpoint in w for w in warnings), warnings


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_every_cost_page_lands_in_raw_payload(
    db, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    wire(monkeypatch, provider)

    CliRunner().invoke(cli.app, ["collect", "--provider", provider])

    with db.connect() as conn:
        bodies: list[Any] = (
            conn.execute(
                text("SELECT body FROM raw_payload WHERE endpoint = :endpoint"),
                {"endpoint": SOURCES[provider].cost_endpoint},
            )
            .scalars()
            .all()
        )
    assert bodies
    assert all("billing_region" in r for b in bodies for d in b["data"] for r in d["results"])


def cost_page_count(db, provider: str) -> int:
    with db.connect() as conn:
        return conn.execute(
            text("SELECT count(*) FROM raw_payload WHERE endpoint = :endpoint"),
            {"endpoint": SOURCES[provider].cost_endpoint},
        ).scalar_one()


def test_prune_raw_deletes_old_cost_pages_and_keeps_fresh_ones(
    db, monkeypatch: pytest.MonkeyPatch
) -> None:
    wire(monkeypatch, "anthropic")
    CliRunner().invoke(cli.app, ["collect", "--provider", "anthropic"])
    old = cost_page_count(db, "anthropic")
    assert old > 0
    days = settings.raw_payload_retention_days
    with db.begin() as conn:
        conn.execute(
            text("UPDATE raw_payload SET fetched_at = :old"),
            {"old": NOW - timedelta(days=days + 1)},
        )
    # A second cycle stores fresh pages, inside the retention period.
    CliRunner().invoke(cli.app, ["collect", "--provider", "anthropic"])
    assert cost_page_count(db, "anthropic") == 2 * old

    result = CliRunner().invoke(cli.app, ["prune-raw"])

    assert result.exit_code == 0, result.output
    assert cost_page_count(db, "anthropic") == old


class BrokenCostSimulator(DriftingSimulator):
    """Forwards to the simulator and drops the amount from each cost result."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        resp = self.sim.request(
            request.method,
            request.url.path,
            params=list(request.url.params.multi_items()),
            headers=dict(request.headers),
        )
        body = resp.json()
        if request.url.path.endswith(self.cost_endpoint):
            for bucket in body["data"]:
                for result in bucket["results"]:
                    del result["amount"]
        return httpx.Response(resp.status_code, json=body, request=request)


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_a_failed_cost_fetch_still_writes_its_row(
    db, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    source_cls = SOURCES[provider]
    broken = BrokenCostSimulator(source_cls.cost_endpoint)
    monkeypatch.setattr(
        getattr(cli, provider),
        source_cls.__name__,
        lambda **_: source_cls(
            base_url=f"http://sim/{provider}",
            admin_key="test-key",
            transport=httpx.MockTransport(broken),
        ),
    )

    result = CliRunner().invoke(cli.app, ["collect", "--provider", provider])

    assert result.exit_code != 0
    with db.connect() as conn:
        run = conn.execute(
            text("SELECT success, rows_written, error FROM collector_run WHERE source = :s"),
            {"s": f"{provider}.cost"},
        ).one()
        usage_rows = conn.execute(text("SELECT count(*) FROM usage_fact")).scalar_one()
    assert run.success is False
    assert run.rows_written == 0
    assert "amount" in run.error
    # The cycle's data stays all-or-nothing: the usage rows roll back (ADR-0008).
    assert usage_rows == 0
