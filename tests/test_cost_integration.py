"""Integration: cost collection stores daily cost_fact rows.

The full pipeline runs against a mock HTTP transport serving real simulator
payloads: fetch_costs -> normalize -> upsert.
"""

from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from monitor.collectors.anthropic import AnthropicUsageSource
from monitor.collectors.openai import OpenAIUsageSource
from monitor.config import settings
from monitor.db.upsert import upsert_cost_rows
from monitor.simulator.app import create_app

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _anthropic_cost_response() -> httpx.Response:
    client = TestClient(create_app())
    resp = client.get(
        "/anthropic/v1/organizations/cost_report",
        params={
            "starting_at": "2026-10-14T00:00:00Z",
            "ending_at": "2026-10-15T00:00:00Z",
            "bucket_width": "1d",
            "group_by": ["description"],
        },
        headers={"x-api-key": "test-key", "anthropic-version": "2023-06-01"},
    )
    return httpx.Response(
        status_code=200,
        json=resp.json(),
        request=httpx.Request(
            "GET",
            "http://testserver/anthropic/v1/organizations/cost_report",
        ),
    )


def _openai_cost_response() -> httpx.Response:
    client = TestClient(create_app())
    resp = client.get(
        "/openai/v1/organization/costs",
        params={
            "start_time": 1729000000,
            "end_time": 1729086400,
            "bucket_width": "1d",
            "group_by": ["project_id", "line_item"],
        },
        headers={"Authorization": "Bearer test-key"},
    )
    return httpx.Response(
        status_code=200,
        json=resp.json(),
        request=httpx.Request(
            "GET",
            "http://testserver/openai/v1/organization/costs",
        ),
    )


@pytest.fixture()
def db():
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE cost_fact, usage_fact, price_table"))
    yield engine
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE cost_fact, usage_fact, price_table"))
    engine.dispose()


class TestCostCollection:
    def test_anthropic_costs_stored(self, db) -> None:
        source = AnthropicUsageSource(
            base_url="http://testserver/anthropic",
            admin_key="test-key",
            transport=httpx.MockTransport(lambda r: _anthropic_cost_response()),
        )
        rows, _ = source.fetch_costs(("2026-10-14T00:00:00Z", "2026-10-15T00:00:00Z"))
        with db.begin() as conn:
            upsert_cost_rows(conn, rows, now=NOW)
            count = conn.execute(text("SELECT count(*) FROM cost_fact")).scalar_one()
        assert count > 0

    def test_openai_costs_stored(self, db) -> None:
        source = OpenAIUsageSource(
            base_url="http://testserver/openai",
            admin_key="test-key",
            transport=httpx.MockTransport(lambda r: _openai_cost_response()),
        )
        rows, _ = source.fetch_costs((1729000000, 1729086400))
        with db.begin() as conn:
            upsert_cost_rows(conn, rows, now=NOW)
            count = conn.execute(text("SELECT count(*) FROM cost_fact")).scalar_one()
        assert count > 0
