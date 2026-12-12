"""Alert notices and the sinks that deliver them (issue #39, ADR-0003).

Every notice states what happened, where (provider, scope, key), how much,
since when, and links to the dashboard and the rule's runbook. The console
sink is the default; the Slack sink is used when a webhook URL is set.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

import httpx

from monitor.rules.lifecycle import NoticeKind

logger = logging.getLogger(__name__)

_HEADINGS: dict[NoticeKind, str] = {
    "fire": "FIRING",
    "reminder": "STILL FIRING",
    "resolve": "RESOLVED",
}


@dataclass(frozen=True)
class Notice:
    """One notice about one alert."""

    kind: NoticeKind
    rule_id: str
    severity: str
    summary: str
    detail: str
    provider: str | None
    scope_id: str | None
    api_key_id: str | None
    amount: str | None
    since: datetime
    resolved_at: datetime | None
    runbook: str


class Sink(Protocol):
    def send(self, notice: Notice) -> None: ...


def _stamp(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M UTC")


def _parts(n: Notice, dashboard_url: str, runbook_base_url: str) -> dict[str, str]:
    where = ", ".join(
        f"{label} {value}"
        for label, value in (("provider", n.provider), ("scope", n.scope_id), ("key", n.api_key_id))
        if value
    )
    when = f"since {_stamp(n.since)}"
    if n.resolved_at is not None:
        when += f", resolved {_stamp(n.resolved_at)}"
    return {
        "heading": f"{_HEADINGS[n.kind]}: {n.summary}",
        "what": n.detail,
        "where": where or "not applicable",
        "how much": n.amount or "not applicable",
        "when": when,
        "rule": f"{n.rule_id} ({n.severity})",
        "dashboard": dashboard_url,
        "runbook": runbook_base_url + n.runbook,
    }


def render_text(n: Notice, *, dashboard_url: str, runbook_base_url: str) -> str:
    """Render a notice as plain text for the console."""
    parts = _parts(n, dashboard_url, runbook_base_url)
    lines = [parts.pop("heading")]
    lines += [f"  {label}: {value}" for label, value in parts.items()]
    return "\n".join(lines)


def slack_payload(n: Notice, *, dashboard_url: str, runbook_base_url: str) -> dict[str, Any]:
    """Build the incoming-webhook payload for a notice."""
    p = _parts(n, dashboard_url, runbook_base_url)
    body = (
        f"*{p['heading']}*\n"
        f"*What:* {p['what']}\n"
        f"*Where:* {p['where']}\n"
        f"*How much:* {p['how much']}\n"
        f"*When:* {p['when']}\n"
        f"*Rule:* {p['rule']}\n"
        f"<{p['dashboard']}|Dashboard> | <{p['runbook']}|Runbook>"
    )
    return {
        "text": p["heading"],
        "blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": body}}],
    }


class ConsoleSink:
    """Prints notices to stdout. The default, and the deployed demo's sink."""

    def __init__(self, *, dashboard_url: str, runbook_base_url: str) -> None:
        self._dashboard_url = dashboard_url
        self._runbook_base_url = runbook_base_url

    def send(self, notice: Notice) -> None:
        text = render_text(
            notice,
            dashboard_url=self._dashboard_url,
            runbook_base_url=self._runbook_base_url,
        )
        print(f"[alert] {text}", flush=True)


class SlackSink:
    """Posts notices to a Slack incoming webhook.

    A rejected post is logged, not raised: alert state is already committed,
    so one failed delivery must not fail the cycle (ADR-0003).
    """

    def __init__(
        self,
        webhook_url: str,
        *,
        dashboard_url: str,
        runbook_base_url: str,
        client: httpx.Client | None = None,
    ) -> None:
        self._webhook_url = webhook_url
        self._dashboard_url = dashboard_url
        self._runbook_base_url = runbook_base_url
        self._client = client or httpx.Client(timeout=10)

    def send(self, notice: Notice) -> None:
        payload = slack_payload(
            notice,
            dashboard_url=self._dashboard_url,
            runbook_base_url=self._runbook_base_url,
        )
        try:
            response = self._client.post(self._webhook_url, json=payload)
        except httpx.HTTPError as exc:
            logger.warning("Slack alert for %s not delivered: %s", notice.rule_id, exc)
            return
        if response.status_code >= 400:
            logger.warning(
                "Slack alert for %s rejected: %s %s",
                notice.rule_id,
                response.status_code,
                response.text[:200],
            )


def make_sink(slack_webhook_url: str, *, dashboard_url: str, runbook_base_url: str) -> Sink:
    """Pick the Slack sink when a webhook is configured, else the console."""
    if slack_webhook_url:
        return SlackSink(
            slack_webhook_url, dashboard_url=dashboard_url, runbook_base_url=runbook_base_url
        )
    return ConsoleSink(dashboard_url=dashboard_url, runbook_base_url=runbook_base_url)
