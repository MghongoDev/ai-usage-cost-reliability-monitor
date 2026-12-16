"""Inventory rules: new keys and models (issue #41, ADR-0007).

A key is seen when it has a key inventory row (at its fetch time) or an
hourly usage row (at its bucket start); a model is seen when it has an hourly
usage row. A key or model is new when its first sighting, over the whole of
history, falls within the last `window`. The provider must also have data
from before the window: on an empty database the first collection sees every
key at once, and none of them is new.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

from monitor.rules.config import parse_duration
from monitor.rules.engine import Finding

DEFAULT_WINDOW = "24h"

_FIRST_SEEN = """
WITH key_rows AS (
    SELECT provider, api_key_id AS id, min(fetched_at) AS first_seen,
           min(scope_id) AS scope_id
    FROM key_inventory
    GROUP BY provider, api_key_id
    UNION ALL
    SELECT provider, api_key_id, min(bucket_start), min(scope_id)
    FROM usage_fact
    WHERE bucket_width = '1h' AND api_key_id IS NOT NULL
    GROUP BY provider, api_key_id
),
entities AS (
    SELECT 'key' AS kind, provider, id, min(first_seen) AS first_seen,
           min(scope_id) AS scope_id
    FROM key_rows
    GROUP BY provider, id
    UNION ALL
    SELECT 'model', provider, model, min(bucket_start), min(scope_id)
    FROM usage_fact
    WHERE bucket_width = '1h' AND model IS NOT NULL
    GROUP BY provider, model
),
providers AS (
    SELECT provider, min(first_seen) AS first_seen
    FROM entities
    GROUP BY provider
)
SELECT e.kind, e.provider, e.id, e.first_seen, e.scope_id
FROM entities e
JOIN providers p ON p.provider = e.provider
WHERE e.first_seen >= :since
  AND e.first_seen <= :now
  AND p.first_seen < :since
ORDER BY e.kind, e.provider, e.id
"""


def new_entity_rule(conn: Connection, params: dict[str, Any], now: datetime) -> list[Finding]:
    """One finding per key or model first seen within the last `window`."""
    since = now - parse_duration(str(params.get("window", DEFAULT_WINDOW)))
    rows = conn.execute(text(_FIRST_SEEN), {"since": since, "now": now}).fetchall()

    findings = []
    for row in rows:
        is_key = row.kind == "key"
        findings.append(
            Finding(
                subject=f"{row.kind}:{row.provider}:{row.id}",
                detail=(
                    f"{'Key' if is_key else 'Model'} {row.id} on {row.provider} was first "
                    f"seen at {row.first_seen.astimezone(now.tzinfo):%Y-%m-%d %H:%M} UTC"
                ),
                provider=row.provider,
                scope_id=row.scope_id,
                api_key_id=row.id if is_key else None,
                amount=f"1 {row.kind}",
            )
        )
    return findings
