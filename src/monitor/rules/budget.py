"""The budget projection rule (#44, ADR-0003, ADR-0013).

Projects each scope's month-end spend from its bills so far and returns a
finding when the projection passes the scope's budget. It reads billed cost,
not the estimate, because the bill is what counts against a budget.

The spend is spread over the time the collected bills cover: from the start
of the month, or from the first bill the monitor holds when that is later, up
to now. Counting by the clock and not by the calendar day keeps the
projection from dropping at midnight, when a day begins with no bill.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text

from monitor.rules.engine import Finding

DEFAULT_THRESHOLD = 1.0
DEFAULT_MIN_DAYS = 2.0

# The newest budget that has started, for each scope, and the month's spend.
MONTH_SPEND = """
SELECT b.scope_id, b.amount_usd AS budget_usd, s.provider, s.spent_usd
FROM (
    SELECT DISTINCT ON (scope_id) scope_id, amount_usd
    FROM budget
    WHERE month <= :month_start
    ORDER BY scope_id, month DESC
) b
JOIN (
    SELECT scope_id, min(provider) AS provider, sum(amount_usd) AS spent_usd
    FROM cost_fact
    WHERE day >= :month_start AND day < :month_end
    GROUP BY scope_id
) s ON s.scope_id = b.scope_id
ORDER BY b.scope_id
"""


def budget_projection_rule(
    conn: Connection, params: dict[str, Any], now: datetime
) -> list[Finding]:
    """One finding per scope whose projected month-end spend passes its budget."""
    threshold = float(params.get("threshold", DEFAULT_THRESHOLD))
    min_days = float(params.get("min_days", DEFAULT_MIN_DAYS))
    if threshold <= 0:
        raise ValueError("the budget_projection rule needs a threshold above 0")
    if min_days <= 0:
        raise ValueError("the budget_projection rule needs min_days above 0")

    now = now.astimezone(UTC)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month_end = (month_start + timedelta(days=32)).replace(day=1)
    first_bill = conn.execute(text("SELECT min(day) FROM cost_fact")).scalar_one()
    if first_bill is None:
        return []
    covered_from = max(
        month_start, datetime(first_bill.year, first_bill.month, first_bill.day, tzinfo=UTC)
    )
    covered = now - covered_from
    if covered < timedelta(days=min_days):
        return []

    findings = []
    rows = conn.execute(
        text(MONTH_SPEND), {"month_start": month_start.date(), "month_end": month_end.date()}
    )
    for row in rows:
        spent, budget = float(row.spent_usd), float(row.budget_usd)
        projected = spent * ((month_end - month_start) / covered)
        if projected <= threshold * budget:
            continue
        findings.append(
            Finding(
                subject=row.scope_id,
                detail=f"{row.scope_id} is on course to spend ${projected:,.2f} in"
                f" {now:%B %Y}, {projected / budget:.0%} of its ${budget:,.2f} budget,"
                f" with ${spent:,.2f} billed since {covered_from:%d %B}",
                provider=row.provider,
                scope_id=row.scope_id,
                amount=f"${projected:,.2f} of ${budget:,.2f}",
            )
        )
    return findings
