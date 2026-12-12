"""Alert notices carry everything an operator needs, on every sink (issue #39).

The spec asks for: what happened, where (provider, scope, key), how much,
since when, a dashboard link and a runbook link.
"""

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from monitor.rules.notify import ConsoleSink, Notification, SlackSink, make_sink, render_text

FIXTURES = Path(__file__).parent / "fixtures" / "slack"
DASHBOARD = "http://localhost:3000/d/overview"
RUNBOOKS = "https://example.com/runbooks/"


def _notification(kind: str = "fire") -> Notification:
    return Notification(
        kind=kind,
        rule_id="governance.key_naming",
        severity="warning",
        summary="API key name breaks the naming convention",
        detail="Key name 'Prod Key!' does not match ^[a-z0-9_-]+$",
        provider="anthropic",
        scope_id="wrkspc_01",
        api_key_id="apikey_01",
        amount="1 key",
        since=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        resolved_at=(datetime(2026, 12, 1, 13, 0, tzinfo=UTC) if kind == "resolve" else None),
        runbook="governance-key-naming.md",
    )


def test_a_fire_notice_states_what_where_how_much_since_and_links() -> None:
    text = render_text(_notification(), dashboard_url=DASHBOARD, runbook_base_url=RUNBOOKS)

    assert "FIRING" in text
    assert "API key name breaks the naming convention" in text
    assert "Key name 'Prod Key!' does not match" in text
    assert "provider anthropic" in text
    assert "scope wrkspc_01" in text
    assert "key apikey_01" in text
    assert "1 key" in text
    assert "since 2026-12-01 12:00 UTC" in text
    assert DASHBOARD in text
    assert "https://example.com/runbooks/governance-key-naming.md" in text


def test_reminder_and_resolve_notices_say_which_they_are() -> None:
    reminder = render_text(
        _notification("reminder"), dashboard_url=DASHBOARD, runbook_base_url=RUNBOOKS
    )
    resolved = render_text(
        _notification("resolve"), dashboard_url=DASHBOARD, runbook_base_url=RUNBOOKS
    )
    assert "STILL FIRING" in reminder
    assert "RESOLVED" in resolved
    assert "resolved 2026-12-01 13:00 UTC" in resolved


def test_missing_where_parts_are_left_out_not_printed_as_none() -> None:
    n = _notification()
    n = Notification(**{**n.__dict__, "scope_id": None})
    text = render_text(n, dashboard_url=DASHBOARD, runbook_base_url=RUNBOOKS)
    assert "None" not in text
    assert "provider anthropic, key apikey_01" in text


def test_console_sink_prints_the_notice(capsys: pytest.CaptureFixture[str]) -> None:
    ConsoleSink(dashboard_url=DASHBOARD, runbook_base_url=RUNBOOKS).send(_notification())
    out = capsys.readouterr().out
    assert out.startswith("[alert] FIRING")
    assert RUNBOOKS + "governance-key-naming.md" in out


def _slack(handler) -> SlackSink:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return SlackSink(
        "https://hooks.slack.com/services/T/B/X",
        dashboard_url=DASHBOARD,
        runbook_base_url=RUNBOOKS,
        client=client,
    )


def test_slack_sink_posts_the_payload_in_the_fixture() -> None:
    expected = json.loads((FIXTURES / "fire_notice.json").read_text())
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text="ok")

    _slack(handler).send(_notification())

    [request] = seen
    assert request.method == "POST"
    assert str(request.url) == "https://hooks.slack.com/services/T/B/X"
    assert json.loads(request.content) == expected


def test_slack_rejection_is_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="invalid_payload")

    with caplog.at_level(logging.WARNING):
        _slack(handler).send(_notification())
    assert "invalid_payload" in caplog.text


def test_the_console_sink_is_the_default_and_slack_needs_a_webhook() -> None:
    console = make_sink("", dashboard_url=DASHBOARD, runbook_base_url=RUNBOOKS)
    slack = make_sink(
        "https://hooks.slack.com/services/T/B/X",
        dashboard_url=DASHBOARD,
        runbook_base_url=RUNBOOKS,
    )
    assert isinstance(console, ConsoleSink)
    assert isinstance(slack, SlackSink)
