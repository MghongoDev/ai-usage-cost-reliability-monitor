"""Self-check rules: the monitor reports its own failures (#42, ADR-0009).

- absence: a collector source has had no successful run within `max_age`.
  The rule checks each source listed in its `sources` param by its exact
  name, so a fresh `anthropic.cost` run cannot hide a stalled
  `anthropic.usage` collector. Backfill runs never count.
- probe_cap: the daily probe spend cap stopped a provider's probes today.
  The cap counts spend per UTC day (#37, ADR-0005), so the alert covers the
  UTC day and resolves once a new day begins.

A quiet dashboard can then be told apart from a broken collector.
"""

from __future__ import annotations

from datetime import UTC, datetime, time
from typing import Any

from sqlalchemy import Connection, text

from monitor.probes.budget import SPEND_CAP
from monitor.rules.config import parse_duration
from monitor.rules.engine import Finding

DEFAULT_MAX_AGE = "1h"

LAST_SUCCESS = """
SELECT source, max(coalesce(finished_at, started_at)) AS last_success
FROM collector_run
WHERE success AND source = ANY(:sources)
GROUP BY source
"""


def absence_rule(conn: Connection, params: dict[str, Any], now: datetime) -> list[Finding]:
    """One finding per listed source with no successful run within max_age."""
    sources = [str(s) for s in params.get("sources", [])]
    if not sources:
        # The list says what should exist; an empty one would watch nothing.
        raise ValueError("the absence rule needs a non-empty `sources` list")
    setting = str(params.get("max_age", DEFAULT_MAX_AGE))
    max_age = parse_duration(setting)
    last = {
        row.source: row.last_success
        for row in conn.execute(text(LAST_SUCCESS), {"sources": sources})
    }
    findings = []
    for source in sources:
        seen = last.get(source)
        if seen is not None and now - seen <= max_age:
            continue
        # Show the time in UTC, whatever the database session's time zone.
        shown = "never" if seen is None else f"last at {seen.astimezone(UTC).isoformat()}"
        findings.append(
            Finding(
                subject=source,
                detail=f"Collector source {source} has no successful run within {setting}"
                f" ({shown})",
                provider=source.split(".", 1)[0],
                amount=shown,
            )
        )
    return findings


# Each provider's first spend-cap skip of the UTC day.
FIRST_CAP_SKIP = """
SELECT DISTINCT ON (provider) provider, skipped_at, spent_usd, cap_usd
FROM probe_skip
WHERE reason = :reason AND skipped_at >= :day_start AND skipped_at <= :now
ORDER BY provider, skipped_at
"""


def probe_cap_rule(conn: Connection, params: dict[str, Any], now: datetime) -> list[Finding]:
    """One finding per provider whose probes the spend cap stopped today (UTC)."""
    day_start = datetime.combine(now.astimezone(UTC).date(), time(0), tzinfo=UTC)
    rows = conn.execute(
        text(FIRST_CAP_SKIP), {"reason": SPEND_CAP, "day_start": day_start, "now": now}
    )
    return [
        Finding(
            subject=row.provider,
            detail=f"Probing for {row.provider} stopped at"
            f" {row.skipped_at.astimezone(UTC).isoformat()}: today's probe spend"
            f" ${row.spent_usd:.2f} reached the ${row.cap_usd:.2f} daily cap",
            provider=row.provider,
            amount=f"${row.spent_usd:.2f} of ${row.cap_usd:.2f}",
        )
        for row in rows
    ]
