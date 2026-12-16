"""Shared test fixtures.

Every test runs with the probe jitter sleep turned off, so a test that runs
`probe` does not wait up to PROBE_JITTER_SECONDS. A test that checks the
jitter patches `cli._sleep` itself (#37, ADR-0005).
"""

import pytest

import monitor.cli as cli


@pytest.fixture(autouse=True)
def no_probe_jitter_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_sleep", lambda seconds: None)
