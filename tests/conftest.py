"""Shared test fixtures.

Every test runs with the probe jitter sleep turned off, so a test that runs
`probe` does not wait up to PROBE_JITTER_SECONDS. A test that checks the
jitter patches `cli._sleep` itself (#37, ADR-0005).

`conn` is a connection with empty cost, usage, price, budget, run and probe
tables, whose writes are rolled back. `collect_at` runs the `collect` command against the
simulator at a fixed time (#44).
"""

from collections.abc import Callable, Iterator
from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.collectors.anthropic import AnthropicUsageSource
from monitor.collectors.openai import OpenAIUsageSource
from monitor.config import settings
from monitor.simulator.app import create_app


@pytest.fixture(autouse=True)
def no_probe_jitter_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_sleep", lambda seconds: None)


@pytest.fixture()
def collect_at(monkeypatch: pytest.MonkeyPatch) -> Callable[[datetime], None]:
    """Run `collect` at a given time, with the simulator on the same clock."""

    def collect(moment: datetime) -> None:
        simulator = TestClient(create_app(clock=lambda: moment))

        def answer(request: httpx.Request) -> httpx.Response:
            response = simulator.request(
                request.method,
                request.url.path,
                params=dict(request.url.params),
                headers=dict(request.headers),
            )
            return httpx.Response(response.status_code, json=response.json(), request=request)

        transport = httpx.MockTransport(answer)
        monkeypatch.setattr(
            cli.anthropic,
            "AnthropicUsageSource",
            lambda **_: AnthropicUsageSource(
                base_url="http://sim/anthropic", admin_key="test-key", transport=transport
            ),
        )
        monkeypatch.setattr(
            cli.openai,
            "OpenAIUsageSource",
            lambda **_: OpenAIUsageSource(
                base_url="http://sim/openai", admin_key="test-key", transport=transport
            ),
        )
        monkeypatch.setattr(cli, "_utcnow", lambda: moment)
        result = CliRunner().invoke(cli.app, ["collect"])
        assert result.exit_code == 0, result.output

    return collect


@pytest.fixture()
def conn() -> Iterator[Connection]:
    """A connection to emptied tables; a test's writes are rolled back."""
    engine = create_engine(settings.database_url)
    with engine.connect() as connection:
        connection.execute(
            text("TRUNCATE usage_fact, cost_fact, price_table, budget, collector_run, probe_result")
        )
        yield connection
        connection.rollback()
    engine.dispose()
