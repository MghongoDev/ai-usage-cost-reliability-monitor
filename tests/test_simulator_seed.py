"""The simulator's data depends on its seed (#38, ADR-0010).

The same seed gives the same responses on every run, so a backtest can be
repeated. A different seed gives different data, so thresholds tuned on one
seed can be checked on another.
"""

from typing import Any

from fastapi.testclient import TestClient

from monitor.simulator.app import create_app

ANTHROPIC_HEADERS = {"x-api-key": "test-key", "anthropic-version": "2023-06-01"}
OPENAI_HEADERS = {"Authorization": "Bearer test-key"}
WEEK = {"starting_at": "2026-11-02T00:00:00Z", "ending_at": "2026-11-09T00:00:00Z"}


def anthropic_week(seed: int) -> list[dict[str, Any]]:
    client = TestClient(create_app(seed=seed, scenarios=[]))
    resp = client.get(
        "/anthropic/v1/organizations/usage_report/messages",
        params={**WEEK, "bucket_width": "1h", "limit": 168},
        headers=ANTHROPIC_HEADERS,
    )
    assert resp.status_code == 200
    return resp.json()["data"]


def openai_week(seed: int) -> list[dict[str, Any]]:
    client = TestClient(create_app(seed=seed, scenarios=[]))
    resp = client.get(
        "/openai/v1/organization/usage/completions",
        params={"start_time": 1793577600, "end_time": 1794182400, "bucket_width": "1d"},
        headers=OPENAI_HEADERS,
    )
    assert resp.status_code == 200
    return resp.json()["data"]


def test_the_same_seed_gives_the_same_usage() -> None:
    assert anthropic_week(7) == anthropic_week(7)
    assert openai_week(7) == openai_week(7)


def test_a_different_seed_gives_different_usage() -> None:
    assert anthropic_week(7) != anthropic_week(8)
    assert openai_week(7) != openai_week(8)
