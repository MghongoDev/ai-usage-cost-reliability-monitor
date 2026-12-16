"""The simulator paginates like the real admin APIs (#36).

`limit` counts buckets per page, with the defaults and maxima documented in
docs/api-notes-anthropic.md and docs/api-notes-openai.md. A window longer
than one page comes back as several pages joined by `next_page`.
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from monitor.simulator.app import create_app

ANTHROPIC_HEADERS = {"x-api-key": "k", "anthropic-version": "2023-06-01"}
OPENAI_HEADERS = {"Authorization": "Bearer k"}

# 2026-10-14T00:00:00Z and the two days after it, in Unix seconds.
DAY0 = 1791936000
DAY = 86400


@pytest.fixture(scope="module")
def sim() -> TestClient:
    return TestClient(create_app())


def anthropic_usage(sim: TestClient, **params: Any) -> Any:
    return sim.get(
        "/anthropic/v1/organizations/usage_report/messages",
        params=params,
        headers=ANTHROPIC_HEADERS,
    )


def openai_usage(sim: TestClient, **params: Any) -> Any:
    return sim.get(
        "/openai/v1/organization/usage/completions", params=params, headers=OPENAI_HEADERS
    )


class TestAnthropicUsage:
    def test_48_hours_at_1h_comes_back_as_two_pages_of_24(self, sim: TestClient) -> None:
        window = {
            "starting_at": "2026-10-14T00:00:00Z",
            "ending_at": "2026-10-16T00:00:00Z",
            "bucket_width": "1h",
        }
        first = anthropic_usage(sim, **window).json()
        assert len(first["data"]) == 24
        assert first["has_more"] is True
        assert first["next_page"]
        assert first["data"][0]["starting_at"] == "2026-10-14T00:00:00Z"

        second = anthropic_usage(sim, **window, page=first["next_page"]).json()
        assert len(second["data"]) == 24
        assert second["has_more"] is False
        assert second["next_page"] is None
        assert second["data"][0]["starting_at"] == "2026-10-15T00:00:00Z"

    def test_limit_sets_the_page_size(self, sim: TestClient) -> None:
        body = anthropic_usage(
            sim,
            starting_at="2026-10-14T00:00:00Z",
            ending_at="2026-10-16T00:00:00Z",
            bucket_width="1h",
            limit=48,
        ).json()
        assert len(body["data"]) == 48
        assert body["has_more"] is False

    def test_1m_accepts_a_limit_up_to_1440(self, sim: TestClient) -> None:
        resp = anthropic_usage(
            sim,
            starting_at="2026-10-14T00:00:00Z",
            ending_at="2026-10-15T00:00:00Z",
            bucket_width="1m",
            limit=1440,
        )
        assert resp.status_code == 200
        assert len(resp.json()["data"]) == 1440

    def test_limit_above_the_width_maximum_is_rejected(self, sim: TestClient) -> None:
        resp = anthropic_usage(sim, starting_at="2026-10-14T00:00:00Z", bucket_width="1d", limit=32)
        assert resp.status_code == 400

    def test_cost_report_pages_at_7_days(self, sim: TestClient) -> None:
        params = {"starting_at": "2026-10-01T00:00:00Z", "ending_at": "2026-10-11T00:00:00Z"}
        first = sim.get(
            "/anthropic/v1/organizations/cost_report", params=params, headers=ANTHROPIC_HEADERS
        ).json()
        assert len(first["data"]) == 7
        assert first["has_more"] is True
        second = sim.get(
            "/anthropic/v1/organizations/cost_report",
            params={**params, "page": first["next_page"]},
            headers=ANTHROPIC_HEADERS,
        ).json()
        assert len(second["data"]) == 3
        assert second["has_more"] is False

    def test_cost_report_rejects_more_than_31_days(self, sim: TestClient) -> None:
        resp = sim.get(
            "/anthropic/v1/organizations/cost_report",
            params={"starting_at": "2026-08-01T00:00:00Z", "ending_at": "2026-09-02T00:00:00Z"},
            headers=ANTHROPIC_HEADERS,
        )
        assert resp.status_code == 400


class TestOpenAIUsage:
    def test_48_hours_at_1h_comes_back_as_two_pages_of_24(self, sim: TestClient) -> None:
        window = {"start_time": DAY0, "end_time": DAY0 + 2 * DAY, "bucket_width": "1h"}
        first = openai_usage(sim, **window).json()
        assert len(first["data"]) == 24
        assert first["has_more"] is True
        assert first["data"][0]["start_time"] == DAY0

        second = openai_usage(sim, **window, page=first["next_page"]).json()
        assert len(second["data"]) == 24
        assert second["has_more"] is False
        assert second["data"][0]["start_time"] == DAY0 + DAY

    def test_window_over_the_1h_limit_is_rejected(self, sim: TestClient) -> None:
        resp = openai_usage(sim, start_time=DAY0, end_time=DAY0 + 8 * DAY, bucket_width="1h")
        assert resp.status_code == 400

    def test_costs_page_at_7_days(self, sim: TestClient) -> None:
        params = {"start_time": DAY0, "end_time": DAY0 + 10 * DAY}
        first = sim.get(
            "/openai/v1/organization/costs", params=params, headers=OPENAI_HEADERS
        ).json()
        assert len(first["data"]) == 7
        assert first["has_more"] is True
        second = sim.get(
            "/openai/v1/organization/costs",
            params={**params, "page": first["next_page"]},
            headers=OPENAI_HEADERS,
        ).json()
        assert len(second["data"]) == 3
        assert second["has_more"] is False

    def test_costs_accept_a_limit_of_180(self, sim: TestClient) -> None:
        resp = sim.get(
            "/openai/v1/organization/costs",
            params={"start_time": DAY0, "end_time": DAY0 + 180 * DAY, "limit": 180},
            headers=OPENAI_HEADERS,
        )
        assert resp.status_code == 200
        assert len(resp.json()["data"]) == 180


def test_anthropic_counts_the_partial_buckets_an_unaligned_window_touches(
    sim: TestClient,
) -> None:
    # 168 hours starting at :30 touch 169 hourly buckets once snapped.
    resp = anthropic_usage(
        sim,
        starting_at="2026-10-14T00:30:00Z",
        ending_at="2026-10-21T00:30:00Z",
        bucket_width="1h",
        limit=168,
    )
    assert resp.status_code == 400
