"""Self-check rules: the monitor reports its own failures (#42, ADR-0009).

- absence: a collector source has had no successful run within `max_age`.
  The rule checks each source listed in its `sources` param by its exact
  name, so a fresh `anthropic.cost` run cannot hide a stalled
  `anthropic.usage` collector. Backfill runs never count.

A quiet dashboard can then be told apart from a broken collector.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, text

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
