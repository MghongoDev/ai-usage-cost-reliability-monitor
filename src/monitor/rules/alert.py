"""Budget-projection rule (to be moved onto the rule engine by #44).

Compares month-to-date spend against the budget for the current month. If the
projected month-end spend exceeds the budget, the rule returns an alert row
for that scope. It is not listed in rules.yaml yet, so the `rules` command
does not run it; #44 converts it to a rule type with a runbook.

The alert lifecycle itself lives in `monitor.rules.lifecycle` and
`monitor.rules.engine` (issue #39, ADR-0003).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Connection

from monitor.db.upsert import budget_projection_query
from monitor.rules.lifecycle import STATE_PENDING

if TYPE_CHECKING:
    from monitor.collectors.base import UsageSource


def evaluate_budget_projection_rule(
    conn: Connection,
    source: UsageSource,
    scope_id: str,
    month: str,
    budget_usd: float,
    threshold_pct: float = 0.8,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Evaluate the budget-projection rule for a scope.

    Checks if the projected month-end spend exceeds the budget (at the
    given threshold). Returns a list of alert row dicts to insert.

    Arguments:
        conn: Database connection.
        source: Usage source (simulator or real API).
        scope_id: The scope to check (e.g., workspace ID).
        month: ISO month string (YYYY-MM).
        budget_usd: Budget amount for the month.
        threshold_pct: Fraction of budget at which to alert (0.0 to 1.0).
        now: Current time (defaults to now()).

    Returns:
        List of alert row dicts.
    """
    if now is None:
        now = datetime.now(UTC)

    # Get budget projection
    rows = budget_projection_query(conn, month=month)

    # Find the row for this scope
    scope_rows = [r for r in rows if r.scope_id == scope_id]
    if not scope_rows:
        return []

    row = scope_rows[0]

    if row.projected_usd is None:
        return []

    # Check if projected spend exceeds budget at threshold
    projected_pct = row.projected_usd / budget_usd if budget_usd > 0 else 0.0

    fingerprint = f"budget.projection.{scope_id}.{month}"

    if projected_pct >= threshold_pct:
        # Alert needed
        row_dict = {
            "fingerprint": fingerprint,
            "rule_id": "budget.projection",
            "subject": scope_id,
            "severity": "warning",
            "state": STATE_PENDING,
            "first_fired_at": now.isoformat(),
            "last_notified_at": None,
            "resolved_at": None,
            "fire_count": 1,
            "message": (
                f"Projected month-end spend ${row.projected_usd:.2f} "
                f"exceeds budget ${budget_usd:.2f} "
                f"({projected_pct * 100:.1f}% of budget)"
            ),
        }
        return [row_dict]

    return []
