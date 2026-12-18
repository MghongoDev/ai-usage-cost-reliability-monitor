"""Outage scenarios act on requests that arrive inside their window (#38, ADR-0010).

The simulator is given a fixed clock and a sleep that records its delays
without waiting. During the provider outage, every request to that
provider's message endpoint either gets a 5xx or waits past the probe
timeout. During the collector outage, that provider's usage and cost
endpoints answer 503. Outside the windows, and for the other provider,
requests are served as usual.
"""

from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from monitor.simulator.app import create_app
from monitor.simulator.scenarios import Scenario, load_scenarios

ROOT = Path(__file__).resolve().parent.parent
SCENARIOS = load_scenarios(ROOT / "scenarios.yaml")
PROBE_TIMEOUT_SECONDS = 30
PROMPT = [{"role": "user", "content": "Reply with the word 'ok'."}]
ANTHROPIC = {"x-api-key": "k", "anthropic-version": "2023-06-01"}
OPENAI = {"Authorization": "Bearer k"}


def scenario(name: str) -> Scenario:
    return next(s for s in SCENARIOS if s.name == name)


class Sim:
    """A simulator app whose clock the test sets, and whose sleeps it records."""

    def __init__(self) -> None:
        self.now = datetime.fromisoformat("2026-01-01T00:00:00+00:00")
        self.sleeps: list[float] = []
        self.client = TestClient(
            create_app(
                seed=42, scenarios=SCENARIOS, clock=lambda: self.now, sleep=self.sleeps.append
            )
        )


def probe_anthropic(sim: Sim) -> int:
    return sim.client.post(
        "/anthropic/v1/messages",
        json={"model": "claude-haiku-5-5", "max_tokens": 5, "messages": PROMPT},
        headers=ANTHROPIC,
    ).status_code


def probe_openai(sim: Sim) -> int:
    return sim.client.post(
        "/openai/v1/chat/completions",
        json={"model": "gpt-4o-mini", "max_tokens": 5, "messages": PROMPT},
        headers=OPENAI,
    ).status_code


def every_minute(s: Scenario) -> list[datetime]:
    return [s.start + timedelta(minutes=m) for m in range(int(s.duration.total_seconds() // 60))]


class TestProviderOutage:
    def test_every_probe_in_the_window_gets_a_5xx_or_a_timeout(self) -> None:
        sim = Sim()
        errors = timeouts = 0
        for minute in every_minute(scenario("provider_outage")):
            sim.now = minute
            waited = len(sim.sleeps)
            status = probe_anthropic(sim)
            if len(sim.sleeps) > waited:
                assert sim.sleeps[-1] > PROBE_TIMEOUT_SECONDS
                timeouts += 1
            else:
                assert 500 <= status < 600
                errors += 1

        share = timeouts / (errors + timeouts)
        assert 0.2 < share < 0.4  # the scenario's timeout_share is 0.3

    def test_probes_before_and_after_the_window_succeed_without_waiting(self) -> None:
        sim = Sim()
        s = scenario("provider_outage")
        for at in (s.start - timedelta(seconds=1), s.end):
            sim.now = at
            assert probe_anthropic(sim) == 200
        assert sim.sleeps == []

    def test_the_other_providers_probes_succeed(self) -> None:
        sim = Sim()
        sim.now = scenario("provider_outage").start + timedelta(hours=1)
        assert probe_openai(sim) == 200
        assert sim.sleeps == []


def openai_usage(sim: Sim) -> int:
    return sim.client.get(
        "/openai/v1/organization/usage/completions",
        params={"start_time": 1790000000, "end_time": 1790003600, "bucket_width": "1h"},
        headers=OPENAI,
    ).status_code


def openai_costs(sim: Sim) -> int:
    return sim.client.get(
        "/openai/v1/organization/costs",
        params={"start_time": 1790000000, "end_time": 1790086400},
        headers=OPENAI,
    ).status_code


def anthropic_usage(sim: Sim) -> int:
    return sim.client.get(
        "/anthropic/v1/organizations/usage_report/messages",
        params={"starting_at": "2026-09-21T00:00:00Z", "ending_at": "2026-09-21T01:00:00Z"},
        headers=ANTHROPIC,
    ).status_code


class TestCollectorOutage:
    def test_usage_and_cost_requests_in_the_window_get_503(self) -> None:
        sim = Sim()
        sim.now = scenario("collector_outage").start + timedelta(hours=2)
        assert openai_usage(sim) == 503
        assert openai_costs(sim) == 503

    def test_requests_before_and_after_the_window_succeed(self) -> None:
        sim = Sim()
        s = scenario("collector_outage")
        for at in (s.start - timedelta(seconds=1), s.end):
            sim.now = at
            assert openai_usage(sim) == 200
            assert openai_costs(sim) == 200

    def test_the_other_providers_usage_is_served(self) -> None:
        sim = Sim()
        sim.now = scenario("collector_outage").start + timedelta(hours=2)
        assert anthropic_usage(sim) == 200
