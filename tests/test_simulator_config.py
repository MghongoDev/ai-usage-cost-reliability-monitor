"""SEED and SCENARIOS_FILE choose what the default simulator serves (#38, ADR-0010).

The container runs the module-level app, built with no arguments, so config
is the only way a backtest or a demo can choose the seed and the scenarios.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from monitor.config import Settings, settings
from monitor.simulator.app import create_app

OUTAGE_AT = datetime(2026, 10, 1, 11, tzinfo=UTC)
ANTHROPIC = {"x-api-key": "k", "anthropic-version": "2023-06-01"}
OPENAI = {"Authorization": "Bearer k"}
DAY = {"starting_at": "2026-11-02T00:00:00Z", "ending_at": "2026-11-03T00:00:00Z", "limit": 24}


@pytest.fixture
def outage_file(tmp_path: Path) -> Path:
    path = tmp_path / "chosen.yaml"
    path.write_text(
        """
scenarios:
  - name: openai_down
    start: 2026-10-01T10:00:00Z
    duration: 3h
    ground_truth: OpenAI collection fails.
    effect: {type: collector_outage, provider: openai}
"""
    )
    return path


def test_seed_and_scenarios_file_are_read_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, outage_file: Path
) -> None:
    monkeypatch.setenv("SEED", "7")
    monkeypatch.setenv("SCENARIOS_FILE", str(outage_file))

    chosen = Settings()

    assert (chosen.seed, chosen.scenarios_file) == (7, str(outage_file))


def test_the_default_app_serves_the_configured_seed_and_scenarios(
    monkeypatch: pytest.MonkeyPatch, outage_file: Path
) -> None:
    monkeypatch.setattr(settings, "seed", 7)
    monkeypatch.setattr(settings, "scenarios_file", str(outage_file))

    configured = TestClient(create_app(clock=lambda: OUTAGE_AT))
    explicit = TestClient(create_app(seed=7, scenarios=[]))

    path = "/anthropic/v1/organizations/usage_report/messages"
    assert (
        configured.get(path, params=DAY, headers=ANTHROPIC).json()
        == explicit.get(path, params=DAY, headers=ANTHROPIC).json()
    )
    usage = configured.get(
        "/openai/v1/organization/usage/completions",
        params={"start_time": 1790000000, "end_time": 1790003600},
        headers=OPENAI,
    )
    assert usage.status_code == 503

