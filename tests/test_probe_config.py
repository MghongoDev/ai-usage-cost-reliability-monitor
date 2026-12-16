"""Probes use their own key and model from config, never an admin key (#37, ADR-0005).

The runner takes its provider as an argument rather than guessing it from
the URL, reads each provider's token fields, and the `probe` command sends
each provider one of its own models with the probe key.
"""

from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.config import settings
from monitor.probes.runner import ProbeRunner
from monitor.simulator.app import create_app


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cli, "_engine", None)
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE probe_result, probe_skip"))
    # Probes skip an unpriced model, so load prices as make migrate does.
    assert CliRunner().invoke(cli.app, ["seed-prices"]).exit_code == 0
    yield engine
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE probe_result, probe_skip"))
    engine.dispose()


@pytest.fixture(scope="module")
def sim() -> TestClient:
    return TestClient(create_app())


def forwarding(sim: TestClient, prefix: str, seen: list[httpx.Request]) -> httpx.MockTransport:
    """Forward every request to the simulator under *prefix*, whatever the host."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        resp = sim.request(
            request.method,
            prefix + request.url.path,
            content=request.content,
            headers=dict(request.headers),
        )
        return httpx.Response(resp.status_code, content=resp.content, request=request)

    return httpx.MockTransport(handler)


@pytest.mark.parametrize(
    ("provider", "model"),
    [("anthropic", "claude-haiku-5-5"), ("openai", "gpt-4o-mini")],
)
def test_probe_against_the_simulator_stores_ok_with_tokens(
    db, sim: TestClient, provider: str, model: str
) -> None:
    seen: list[httpx.Request] = []
    with db.begin() as conn:
        ProbeRunner(
            provider=provider,
            base_url="http://gateway.example",
            api_key="probe-key",
            model=model,
            transport=forwarding(sim, f"/{provider}", seen),
            conn=conn,
        ).probe_once()
    with db.connect() as conn:
        row = conn.execute(text("SELECT * FROM probe_result")).one()
    assert row.provider == provider
    assert row.outcome == "ok"
    assert row.status_code == 200
    assert row.latency_ms is not None
    assert row.input_tokens > 0
    assert row.output_tokens == 1


def test_probe_command_uses_probe_keys_and_each_providers_model(
    db, sim: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = cli.config.settings
    # Base URLs that name neither provider: the provider must come from config.
    monkeypatch.setattr(s, "anthropic_base_url", "http://gateway-one.example")
    monkeypatch.setattr(s, "openai_base_url", "http://gateway-two.example")
    monkeypatch.setattr(s, "anthropic_admin_key", "ADMIN-anthropic")
    monkeypatch.setattr(s, "openai_admin_key", "ADMIN-openai")
    monkeypatch.setattr(s, "anthropic_probe_key", "probe-anthropic")
    monkeypatch.setattr(s, "openai_probe_key", "probe-openai")

    seen: dict[str, list[httpx.Request]] = {"anthropic": [], "openai": []}
    real_runner = cli.probe_runner.ProbeRunner

    def runner(**kwargs: Any) -> ProbeRunner:
        provider = kwargs["provider"]
        return real_runner(**kwargs, transport=forwarding(sim, f"/{provider}", seen[provider]))

    monkeypatch.setattr(cli.probe_runner, "ProbeRunner", runner)

    result = CliRunner().invoke(cli.app, ["probe"])

    assert result.exit_code == 0, result.output
    (anthropic_request,) = seen["anthropic"]
    (openai_request,) = seen["openai"]
    assert anthropic_request.headers["x-api-key"] == "probe-anthropic"
    assert openai_request.headers["authorization"] == "Bearer probe-openai"
    for request in (anthropic_request, openai_request):
        assert "ADMIN" not in str(request.headers)
    with db.connect() as conn:
        rows = conn.execute(
            text("SELECT provider, model, outcome FROM probe_result ORDER BY provider")
        ).fetchall()
    assert [tuple(r) for r in rows] == [
        ("anthropic", s.anthropic_probe_model, "ok"),
        ("openai", s.openai_probe_model, "ok"),
    ]
    assert s.anthropic_probe_model.startswith("claude-")
    assert s.openai_probe_model.startswith("gpt-")


def test_probe_refuses_a_probe_key_that_is_the_admin_key(
    db, sim: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = cli.config.settings
    monkeypatch.setattr(s, "openai_admin_key", "sk-admin-same")
    monkeypatch.setattr(s, "openai_probe_key", "sk-admin-same")
    sent: list[httpx.Request] = []
    real_runner = cli.probe_runner.ProbeRunner

    def runner(**kwargs: Any) -> ProbeRunner:
        return real_runner(**kwargs, transport=forwarding(sim, f"/{kwargs['provider']}", sent))

    monkeypatch.setattr(cli.probe_runner, "ProbeRunner", runner)

    result = CliRunner().invoke(cli.app, ["probe"])

    assert result.exit_code != 0
    assert "OPENAI_PROBE_KEY is the admin key" in result.output
    assert sent == []
