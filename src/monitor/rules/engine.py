"""The rule engine: apply one evaluation of a rule to its alerts (issue #39, ADR-0003).

A rule returns the findings whose condition holds now. The engine treats each
finding's fingerprint (rule id plus subject) as a true evaluation, and every
open alert of the same rule that has no finding as a false one, so alerts
resolve because their condition cleared, not after a fixed count.

State is read from and written to `alert_event` in the caller's transaction.
The notices are returned, not sent: the caller sends them after the commit,
so a restart never resends a notice for state that was saved.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Connection, text

from monitor.rules.lifecycle import STATE_FIRING, STATE_PENDING, AlertState, step
from monitor.rules.notify import Notification

if TYPE_CHECKING:
    from monitor.rules.config import RuleSpec


@dataclass(frozen=True)
class Finding:
    """One subject for which a rule's condition holds in this evaluation."""

    subject: str
    detail: str
    provider: str | None = None
    scope_id: str | None = None
    api_key_id: str | None = None
    amount: str | None = None


def fingerprint(rule_id: str, subject: str) -> str:
    """The alert's identity: rule plus subject."""
    return f"{rule_id}:{subject}"


def evaluate_rule(
    conn: Connection, rule: RuleSpec, findings: list[Finding], now: datetime
) -> list[Notification]:
    """Advance every alert of `rule` by one evaluation; return the notices due."""
    current = {fingerprint(rule.id, f.subject): f for f in findings}
    stored = {
        row["fingerprint"]: row
        for row in conn.execute(
            text(
                """
                SELECT fingerprint, subject, state, first_fired_at, last_notified_at,
                       resolved_at, fire_count, true_streak, clear_streak, message,
                       provider, scope_id, api_key_id, amount
                FROM alert_event
                WHERE rule_id = :rule_id
                  AND (state IN (:pending, :firing) OR fingerprint = ANY(:fingerprints))
                """
            ),
            {
                "rule_id": rule.id,
                "pending": STATE_PENDING,
                "firing": STATE_FIRING,
                "fingerprints": list(current),
            },
        ).mappings()
    }

    notices: list[Notification] = []
    for fp in sorted(current.keys() | stored.keys()):
        row = stored.get(fp)
        finding = current.get(fp) or _finding_from_row(row)
        new, notice = step(_state_from_row(row), fp in current, now, rule.policy)
        if new is None:
            if row is not None:
                conn.execute(text("DELETE FROM alert_event WHERE fingerprint = :fp"), {"fp": fp})
            continue
        _store(conn, rule, fp, finding, new, now)
        if notice is not None:
            notices.append(
                Notification(
                    kind=notice,
                    rule_id=rule.id,
                    severity=rule.severity,
                    summary=rule.summary,
                    detail=finding.detail,
                    provider=finding.provider,
                    scope_id=finding.scope_id,
                    api_key_id=finding.api_key_id,
                    amount=finding.amount,
                    since=new.first_fired_at,
                    resolved_at=new.resolved_at if notice == "resolve" else None,
                    runbook=rule.runbook,
                )
            )
    return notices


def _state_from_row(row: Any) -> AlertState | None:
    if row is None:
        return None
    return AlertState(
        state=row["state"],
        first_fired_at=row["first_fired_at"],
        true_streak=row["true_streak"],
        clear_streak=row["clear_streak"],
        fire_count=row["fire_count"],
        last_notified_at=row["last_notified_at"],
        resolved_at=row["resolved_at"],
    )


def _finding_from_row(row: Any) -> Finding:
    """Details for an alert whose condition no longer holds: the last ones seen."""
    return Finding(
        subject=row["subject"] or "",
        detail=row["message"] or "",
        provider=row["provider"],
        scope_id=row["scope_id"],
        api_key_id=row["api_key_id"],
        amount=row["amount"],
    )


def _store(
    conn: Connection,
    rule: RuleSpec,
    fp: str,
    finding: Finding,
    state: AlertState,
    now: datetime,
) -> None:
    conn.execute(
        text(
            """
            INSERT INTO alert_event (
                fingerprint, rule_id, subject, severity, state, first_fired_at,
                last_notified_at, resolved_at, fire_count, message, provider,
                scope_id, api_key_id, amount, true_streak, clear_streak,
                last_evaluated_at
            ) VALUES (
                :fingerprint, :rule_id, :subject, :severity, :state, :first_fired_at,
                :last_notified_at, :resolved_at, :fire_count, :message, :provider,
                :scope_id, :api_key_id, :amount, :true_streak, :clear_streak,
                :last_evaluated_at
            )
            ON CONFLICT (fingerprint) DO UPDATE SET
                rule_id = EXCLUDED.rule_id,
                subject = EXCLUDED.subject,
                severity = EXCLUDED.severity,
                state = EXCLUDED.state,
                first_fired_at = EXCLUDED.first_fired_at,
                last_notified_at = EXCLUDED.last_notified_at,
                resolved_at = EXCLUDED.resolved_at,
                fire_count = EXCLUDED.fire_count,
                message = EXCLUDED.message,
                provider = EXCLUDED.provider,
                scope_id = EXCLUDED.scope_id,
                api_key_id = EXCLUDED.api_key_id,
                amount = EXCLUDED.amount,
                true_streak = EXCLUDED.true_streak,
                clear_streak = EXCLUDED.clear_streak,
                last_evaluated_at = EXCLUDED.last_evaluated_at
            """
        ),
        {
            "fingerprint": fp,
            "rule_id": rule.id,
            "subject": finding.subject,
            "severity": rule.severity,
            "state": state.state,
            "first_fired_at": state.first_fired_at,
            "last_notified_at": state.last_notified_at,
            "resolved_at": state.resolved_at,
            "fire_count": state.fire_count,
            "message": finding.detail,
            "provider": finding.provider,
            "scope_id": finding.scope_id,
            "api_key_id": finding.api_key_id,
            "amount": finding.amount,
            "true_streak": state.true_streak,
            "clear_streak": state.clear_streak,
            "last_evaluated_at": now,
        },
    )
