"""A simulated bill follows the usage served for the same scope and day (#44, ADR-0010, ADR-0013).

Reads usage and bills through the HTTP endpoints. RATES holds the prices from
docs/api-notes-anthropic.md and docs/api-notes-openai.md, written out here so
a wrong rate in the simulator shows up.
"""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from monitor.simulator.app import create_app
from monitor.simulator.scenarios import Scenario, load_scenarios

DAY = datetime(2026, 12, 15, tzinfo=UTC)
# USD per million tokens: input, cached input, 5m cache write, 1h cache write, output.
RATES = {
    "claude-opus-5-5": (4.00, 0.20, 5.00, 8.00, 20.00),
    "claude-sonnet-5": (2.00, 0.20, 2.50, 4.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.01, 0.125, 0.20, 0.50),
    "gpt-4o": (2.50, 1.25, 2.50, 2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.075, 0.15, 0.15, 0.60),
    "o3-mini": (1.10, 0.55, 1.10, 1.10, 4.40),
}


def simulator(
    now: datetime = DAY + timedelta(days=30), scenarios: list[Scenario] | None = None
) -> TestClient:
    return TestClient(create_app(scenarios=scenarios or [], clock=lambda: now))


def usage(sim: TestClient, provider: str, day: datetime) -> list[dict[str, Any]]:
    """Every usage row served for one day, with the same token names for both providers."""
    end = day + timedelta(days=1)
    if provider == "anthropic":
        body = sim.get(
            "/anthropic/v1/organizations/usage_report/messages",
            params={
                "starting_at": day.isoformat(),
                "ending_at": end.isoformat(),
                "bucket_width": "1h",
                "limit": 24,
            },
            headers={"x-api-key": "k", "anthropic-version": "2023-06-01"},
        ).json()
    else:
        body = sim.get(
            "/openai/v1/organization/usage/completions",
            params={
                "start_time": int(day.timestamp()),
                "end_time": int(end.timestamp()),
                "bucket_width": "1h",
                "limit": 24,
            },
            headers={"Authorization": "Bearer k"},
        ).json()
    rows = []
    for hour, bucket in enumerate(body["data"]):
        for r in bucket["results"]:
            if provider == "anthropic":
                writes = r["cache_creation"]
                tokens = (
                    r["uncached_input_tokens"],
                    r["cache_read_input_tokens"],
                    writes["ephemeral_5m_input_tokens"],
                    writes["ephemeral_1h_input_tokens"],
                    r["output_tokens"],
                )
                scope = r["workspace_id"]
            else:
                tokens = (
                    r["input_uncached_tokens"],
                    r["input_cached_tokens"],
                    r["input_cache_write_tokens"],
                    0,
                    r["output_tokens"],
                )
                scope = r["project_id"]
            rows.append({"hour": hour, "scope": scope, "model": r["model"], "tokens": tokens})
    return rows


def bill(sim: TestClient, provider: str, day: datetime) -> dict[str, float]:
    """What one day's cost report charges each scope, in USD."""
    end = day + timedelta(days=1)
    total: dict[str, float] = defaultdict(float)
    if provider == "anthropic":
        body = sim.get(
            "/anthropic/v1/organizations/cost_report",
            params={"starting_at": day.isoformat(), "ending_at": end.isoformat()},
            headers={"x-api-key": "k", "anthropic-version": "2023-06-01"},
        ).json()
        for r in body["data"][0]["results"]:
            total[r["workspace_id"]] += float(r["amount"]) / 100  # cents
    else:
        body = sim.get(
            "/openai/v1/organization/costs",
            params={"start_time": int(day.timestamp()), "end_time": int(end.timestamp())},
            headers={"Authorization": "Bearer k"},
        ).json()
        for r in body["data"][0]["results"]:
            total[r["project_id"]] += float(r["amount"]["value"])
    return dict(total)


def priced(rows: list[dict[str, Any]]) -> dict[str, float]:
    total: dict[str, float] = defaultdict(float)
    for row in rows:
        rates = RATES[row["model"]]
        total[row["scope"]] += sum(t * r for t, r in zip(row["tokens"], rates, strict=True)) / 1e6
    return dict(total)


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_a_bill_charges_each_scope_for_the_usage_it_was_served(provider: str) -> None:
    sim = simulator()
    expected = priced(usage(sim, provider, DAY))

    assert len(expected) > 1
    assert bill(sim, provider, DAY) == pytest.approx(expected)


def test_todays_bill_covers_only_the_hours_that_have_started() -> None:
    sim = simulator(now=DAY + timedelta(hours=12, minutes=30))
    so_far = [row for row in usage(sim, "anthropic", DAY) if row["hour"] <= 12]

    assert bill(sim, "anthropic", DAY) == pytest.approx(priced(so_far))
    assert bill(sim, "anthropic", DAY + timedelta(days=1)) == {}


def test_a_runaway_loop_raises_the_bill() -> None:
    day = datetime(2026, 10, 1, tzinfo=UTC)
    scenarios = load_scenarios("scenarios.yaml")

    clean = sum(bill(simulator(), "anthropic", day).values())
    incident = sum(bill(simulator(scenarios=scenarios), "anthropic", day).values())

    assert incident > clean * 2


def test_a_model_the_price_table_lacks_is_still_billed() -> None:
    day = datetime(2026, 10, 5, tzinfo=UTC)
    sim = simulator(scenarios=load_scenarios("scenarios.yaml"))
    body = sim.get(
        "/anthropic/v1/organizations/cost_report",
        params={
            "starting_at": day.isoformat(),
            "ending_at": (day + timedelta(days=1)).isoformat(),
        },
        headers={"x-api-key": "k", "anthropic-version": "2023-06-01"},
    ).json()

    new_model = [r for r in body["data"][0]["results"] if r["model"] == "claude-opus-6"]
    assert sum(float(r["amount"]) for r in new_model) > 0
