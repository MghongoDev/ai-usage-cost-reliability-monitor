"""Each usage scenario in scenarios.yaml shows in the simulator's usage (#38, ADR-0010).

Each test compares the simulator running the shipped scenarios with the same
seed running none, the clean baseline. A usage effect applies to the hourly
buckets that start inside its scenario's window, and to no other bucket.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from monitor.simulator.app import create_app
from monitor.simulator.scenarios import Scenario, load_scenarios

ROOT = Path(__file__).resolve().parent.parent
SEED = 42
SCENARIOS = load_scenarios(ROOT / "scenarios.yaml")
TOKEN_FIELDS = {
    "anthropic": ("uncached_input_tokens", "cache_read_input_tokens", "output_tokens"),
    "openai": ("input_uncached_tokens", "input_cached_tokens", "output_tokens"),
}

Hours = dict[datetime, list[dict[str, Any]]]


@pytest.fixture(scope="module")
def injected() -> TestClient:
    return TestClient(create_app(seed=SEED, scenarios=SCENARIOS))


@pytest.fixture(scope="module")
def baseline() -> TestClient:
    return TestClient(create_app(seed=SEED, scenarios=[]))


def scenario(name: str) -> Scenario:
    return next(s for s in SCENARIOS if s.name == name)


def usage(client: TestClient, provider: str, start: datetime, end: datetime) -> Hours:
    """Hourly usage results keyed by bucket start, fetched a week at a time."""
    hours: Hours = {}
    cursor = start
    while cursor < end:
        chunk_end = min(cursor + timedelta(days=7), end)
        if provider == "anthropic":
            resp = client.get(
                "/anthropic/v1/organizations/usage_report/messages",
                params={
                    "starting_at": cursor.isoformat().replace("+00:00", "Z"),
                    "ending_at": chunk_end.isoformat().replace("+00:00", "Z"),
                    "bucket_width": "1h",
                    "limit": 168,
                },
                headers={"x-api-key": "k", "anthropic-version": "2023-06-01"},
            )
            assert resp.status_code == 200
            for bucket in resp.json()["data"]:
                at = datetime.fromisoformat(bucket["starting_at"].replace("Z", "+00:00"))
                hours[at] = bucket["results"]
        else:
            resp = client.get(
                "/openai/v1/organization/usage/completions",
                params={
                    "start_time": int(cursor.timestamp()),
                    "end_time": int(chunk_end.timestamp()),
                    "bucket_width": "1h",
                    "limit": 168,
                },
                headers={"Authorization": "Bearer k"},
            )
            assert resp.status_code == 200
            for bucket in resp.json()["data"]:
                hours[datetime.fromtimestamp(bucket["start_time"], tz=UTC)] = bucket["results"]
        cursor = chunk_end
    return hours


def row_for(results: list[dict[str, Any]], key: str) -> dict[str, Any] | None:
    return next((r for r in results if r["api_key_id"] == key), None)


def tokens(row: dict[str, Any], provider: str) -> int:
    return sum(row[f] for f in TOKEN_FIELDS[provider])


def window_hours(s: Scenario) -> list[datetime]:
    return [s.start + timedelta(hours=h) for h in range(int(s.duration.total_seconds() // 3600))]


def test_runaway_loop_multiplies_one_keys_tokens_every_hour(injected, baseline) -> None:
    s = scenario("runaway_loop")
    key = s.effect.key  # type: ignore[union-attr]
    got = usage(injected, "anthropic", s.start, s.end)
    clean = usage(baseline, "anthropic", s.start, s.end)

    compared = 0
    for hour in window_hours(s):
        spiked = row_for(got[hour], key)
        assert spiked is not None, f"{key} reports no usage at {hour}"
        before = row_for(clean[hour], key)
        if before is not None:
            assert tokens(spiked, "anthropic") == 10 * tokens(before, "anthropic")
            compared += 1
        others = [r for r in got[hour] if r["api_key_id"] != key]
        assert others == [r for r in clean[hour] if r["api_key_id"] != key]
    assert compared > 0


def test_new_model_appears_on_one_key_only_inside_its_window(injected) -> None:
    s = scenario("new_model")
    effect = s.effect
    got = usage(injected, "anthropic", s.start - timedelta(days=4), s.end + timedelta(days=2))

    inside = [r for h, rows in got.items() if s.active_at(h) for r in rows]
    outside = [r for h, rows in got.items() if not s.active_at(h) for r in rows]
    new = [r for r in inside if r["model"] == effect.model]  # type: ignore[union-attr]
    assert len(new) == len(window_hours(s))
    assert {r["api_key_id"] for r in new} == {effect.key}  # type: ignore[union-attr]
    assert all(r["model"] != effect.model for r in outside)  # type: ignore[union-attr]


def test_slow_drift_rises_to_its_multiplier_by_the_end(injected, baseline) -> None:
    s = scenario("slow_usage_drift")

    def ratio(day_start: datetime) -> float:
        got = usage(injected, "openai", day_start, day_start + timedelta(days=1))
        clean = usage(baseline, "openai", day_start, day_start + timedelta(days=1))
        total = sum(tokens(r, "openai") for rows in got.values() for r in rows)
        clean_total = sum(tokens(r, "openai") for rows in clean.values() for r in rows)
        return total / clean_total

    first_day, mid, last_day = s.start, s.start + s.duration / 2, s.end - timedelta(days=1)
    assert ratio(first_day) == pytest.approx(1.0, abs=0.02)
    assert ratio(mid) == pytest.approx(1.25, abs=0.02)
    assert ratio(last_day) == pytest.approx(1.5, abs=0.03)


def test_dormant_key_reports_usage_only_inside_its_window(injected) -> None:
    s = scenario("dormant_key_wakes")
    key = s.effect.key  # type: ignore[union-attr]
    got = usage(injected, "anthropic", s.start - timedelta(days=7), s.end + timedelta(days=2))

    used = sorted(h for h, rows in got.items() if row_for(rows, key) is not None)
    assert used == window_hours(s)


def test_cache_hit_collapse_moves_cached_input_to_uncached(injected, baseline) -> None:
    s = scenario("cache_hit_collapse")
    got = usage(injected, "anthropic", s.start, s.end)
    clean = usage(baseline, "anthropic", s.start, s.end)

    collapsed = [(g, c) for h in window_hours(s) for g, c in zip(got[h], clean[h], strict=True)]
    assert any(c["cache_read_input_tokens"] > 0 for _, c in collapsed)
    for g, c in collapsed:
        assert g["cache_read_input_tokens"] == 0
        assert g["uncached_input_tokens"] == (
            c["uncached_input_tokens"] + c["cache_read_input_tokens"]
        )
        assert g["output_tokens"] == c["output_tokens"]


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_usage_outside_every_window_matches_the_clean_baseline(
    injected, baseline, provider: str
) -> None:
    start = min(s.start for s in SCENARIOS) - timedelta(days=3)
    end = max(s.end for s in SCENARIOS) + timedelta(days=3)
    got = usage(injected, provider, start, end)
    clean = usage(baseline, provider, start, end)

    outside = [h for h in got if not any(s.active_at(h) for s in SCENARIOS)]
    assert len(outside) > 24 * 14
    for hour in outside:
        assert got[hour] == clean[hour], hour
