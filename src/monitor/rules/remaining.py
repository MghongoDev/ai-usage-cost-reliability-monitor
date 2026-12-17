"""Remaining rules for Tracer 12.

Rule types:
- slo_burn: alert when probe errors burn the SLO error budget (#45)

New keys and models, dormant and unused keys, and key owners moved to the
rule engine in #41 (monitor.rules.inventory and monitor.rules.governance).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text

logger = logging.getLogger(__name__)


def _now() -> datetime:
    """Return the current UTC datetime."""
    return datetime.now(UTC)


def _lstamp(ts: datetime) -> str:
    """Convert a datetime to an ISO timestamp string."""
    return ts.isoformat()


def slo_burn_rule(
    conn: Connection,
    provider: str,
    threshold_pct: float = 5.0,
    window_days: int = 7,
) -> list[dict[str, Any]]:
    """Check SLO error-budget burn rate.

    Returns a list of alert row dicts if the SLO burn rate exceeds the
    threshold over the specified window.
    """
    now = _now()
    cutoff = now - timedelta(days=window_days)

    alerts = []

    # Fetch SLO metrics for the provider
    rows = conn.execute(
        text(
            """
            SELECT availability_pct, error_budget_burn_pct
            FROM sloe_metric
            WHERE provider = :provider
              AND start >= :cutoff
            ORDER BY start DESC
            """
        ),
        {
            "provider": provider,
            "cutoff": cutoff.isoformat(),
        },
    ).fetchall()

    if not rows:
        # No SLO data yet - can't evaluate
        return []

    # Compute the average availability over the window
    available_metrics = [r.availability_pct for r in rows if r.availability_pct is not None]

    if not available_metrics:
        # No data - unknown, don't alert
        return []

    avg_availability = sum(available_metrics) / len(available_metrics)
    avg_burn = sum(r.error_budget_burn_pct for r in rows if r.error_budget_burn_pct) / len(rows)

    if avg_burn >= threshold_pct:
        alerts.append(
            {
                "fingerprint": f"slo.burn.{provider}",
                "rule_id": "slo.burn",
                "subject": provider,
                "severity": "warning",
                "state": "pending",
                "first_fired_at": _lstamp(now),
                "last_notified_at": None,
                "resolved_at": None,
                "fire_count": 1,
                "message": (
                    f"SLO burn rate for {provider} is {avg_burn:.2f}% "
                    f"over the last {window_days} days "
                    f"(availability {avg_availability:.2f}%)"
                ),
            }
        )

    return alerts
