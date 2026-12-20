"""The budget projection rule (#44, ADR-0003, ADR-0013).

Projects each scope's month-end spend from its bills so far and returns a
finding when the projection passes the scope's budget. It reads billed cost,
not the estimate, because the bill is what counts against a budget.

The spend is spread over the time the provider's collected bills cover. That
runs from the start of the month, or the provider's first bill when later, to
its last successful cost collection. So a new day with no bill yet, or a
stalled collector, does not pass for a drop in spend.

A projection needs min_days of bills. Spend already past the budget does not
wait for them.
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

# From when to when the monitor holds each provider's bills. With no recorded
# run, the bills count as up to date.
BILL_COVERAGE = """
SELECT
    c.provider,
    min(c.day)::timestamp AT TIME ZONE 'UTC' AS first_bill,
    coalesce(
        (
            SELECT max(r.window_end)
            FROM collector_run r
            WHERE r.source = c.provider || '.cost' AND r.success AND r.window_end <= :now
        ),
        :now
    ) AS billed_until
FROM cost_fact c
GROUP BY c.provider
"""


def budget_projection_rule(
    conn: Connection, params: dict[str, Any], now: datetime
) -> list[Finding]:
    """One finding per scope whose spend, billed or projected, passes its budget."""
    threshold = float(params.get("threshold", DEFAULT_THRESHOLD))
    min_days = float(params.get("min_days", DEFAULT_MIN_DAYS))
    if threshold <= 0:
        raise ValueError("the budget_projection rule needs a threshold above 0")
    if min_days <= 0:
        raise ValueError("the budget_projection rule needs min_days above 0")

    now = now.astimezone(UTC)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month_end = (month_start + timedelta(days=32)).replace(day=1)
    coverage = {
        row.provider: (max(month_start, row.first_bill.astimezone(UTC)), row.billed_until)
        for row in conn.execute(text(BILL_COVERAGE), {"now": now})
    }

    findings = []
    rows = conn.execute(
        text(MONTH_SPEND), {"month_start": month_start.date(), "month_end": month_end.date()}
    )
    for row in rows:
        covered_from, covered_until = coverage[row.provider]
        covered = covered_until - covered_from
        spent, budget = float(row.spent_usd), float(row.budget_usd)
        limit = threshold * budget
        if spent > limit:
            reached = spent
            what = f"has already been billed ${spent:,.2f} in {now:%B %Y}"
            basis = ""
        elif covered >= timedelta(days=min_days):
            reached = spent * ((month_end - month_start) / covered)
            what = f"is on course to spend ${reached:,.2f} in {now:%B %Y}"
            basis = f", with ${spent:,.2f} billed since {covered_from:%d %B}"
        else:
            continue
        if reached <= limit:
            continue
        findings.append(
            Finding(
                subject=row.scope_id,
                detail=f"{row.scope_id} {what}, {reached / budget:.0%} of its"
                f" ${budget:,.2f} budget{basis}",
                provider=row.provider,
                scope_id=row.scope_id,
                amount=f"${reached:,.2f} of ${budget:,.2f}",
            )
        )
    return findings
