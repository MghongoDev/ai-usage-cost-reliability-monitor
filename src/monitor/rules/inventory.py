"""Inventory rules: new keys and models, and dormant keys (issue #41, ADR-0007).

A key is seen at the earliest of its provider creation time, its first key
inventory fetch and its first hourly usage row; a model is seen at its first
hourly usage row. Creation time counts because a backfill writes usage but
no inventory, so the first fetch after it lists keys that are months old.

A key or model is new when its first sighting, over the whole of history,
falls within the last `window`. The monitor must also have stored data for
the provider (an inventory fetch or a usage row, not a creation time) from
before the window: on an empty database the first collection sees every
key at once, and none of them is new.

A key is dormant when its earliest hourly usage in the last `window` comes
after at least `dormant_after` with no usage, and the key was seen before
that quiet stretch began. A key never used since it was first seen counts
as quiet from then. The provider must have been watched, through inventory
fetches or usage rows, since the quiet stretch began: without that, the
monitor cannot tell a quiet key from one it was not watching.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

from monitor.rules.config import parse_duration
from monitor.rules.engine import Finding

DEFAULT_WINDOW = "24h"
DEFAULT_DORMANT_AFTER = "14d"

_FIRST_SEEN = """
WITH key_rows AS (
    SELECT provider, api_key_id AS id,
           least(min(fetched_at), min(created_at)) AS first_seen,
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
    -- When the monitor started watching: stored data only, not creation times.
    SELECT provider, min(at) AS first_seen
    FROM (
        SELECT provider, fetched_at AS at FROM key_inventory
        UNION ALL
        SELECT provider, bucket_start FROM usage_fact WHERE bucket_width = '1h'
    ) stored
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
                    f"seen at {_utc(row.first_seen, now)}"
                ),
                provider=row.provider,
                scope_id=row.scope_id,
                api_key_id=row.id if is_key else None,
                amount=f"1 {row.kind}",
            )
        )
    return findings


_WOKEN = """
WITH woken AS (
    SELECT provider, api_key_id, min(bucket_start) AS woke, min(scope_id) AS scope_id
    FROM usage_fact
    WHERE bucket_width = '1h'
      AND api_key_id IS NOT NULL
      AND bucket_start >= :since
      AND bucket_start <= :now
    GROUP BY provider, api_key_id
)
SELECT w.provider, w.api_key_id, w.woke, w.scope_id,
       (SELECT max(u.bucket_start) FROM usage_fact u
        WHERE u.provider = w.provider AND u.api_key_id = w.api_key_id
          AND u.bucket_width = '1h' AND u.bucket_start < w.woke) AS last_used,
       least(
           (SELECT least(min(k.fetched_at), min(k.created_at)) FROM key_inventory k
            WHERE k.provider = w.provider AND k.api_key_id = w.api_key_id),
           (SELECT min(u.bucket_start) FROM usage_fact u
            WHERE u.provider = w.provider AND u.api_key_id = w.api_key_id
              AND u.bucket_width = '1h')
       ) AS first_seen,
       least(
           (SELECT min(k.fetched_at) FROM key_inventory k WHERE k.provider = w.provider),
           (SELECT min(u.bucket_start) FROM usage_fact u
            WHERE u.provider = w.provider AND u.bucket_width = '1h')
       ) AS watched_since
FROM woken w
ORDER BY w.provider, w.api_key_id
"""


def dormant_key_rule(conn: Connection, params: dict[str, Any], now: datetime) -> list[Finding]:
    """One finding per key used within `window` after `dormant_after` unused."""
    since = now - parse_duration(str(params.get("window", DEFAULT_WINDOW)))
    quiet = parse_duration(str(params.get("dormant_after", DEFAULT_DORMANT_AFTER)))
    rows = conn.execute(text(_WOKEN), {"since": since, "now": now}).fetchall()

    findings = []
    for row in rows:
        quiet_from = row.woke - quiet
        if row.first_seen > quiet_from or row.watched_since > quiet_from:
            continue
        if row.last_used is not None and row.last_used >= quiet_from:
            continue
        before = (
            f"its first use since {_utc(row.last_used, now)}"
            if row.last_used is not None
            else f"its first use since it was first seen at {_utc(row.first_seen, now)}"
        )
        findings.append(
            Finding(
                subject=f"{row.provider}:{row.api_key_id}",
                detail=(
                    f"Key {row.api_key_id} on {row.provider} was used at "
                    f"{_utc(row.woke, now)}, {before}"
                ),
                provider=row.provider,
                scope_id=row.scope_id,
                api_key_id=row.api_key_id,
                amount="1 key",
            )
        )
    return findings


def _utc(moment: datetime, now: datetime) -> str:
    """Format a database time in the time zone of *now*, which is UTC."""
    return f"{moment.astimezone(now.tzinfo):%Y-%m-%d %H:%M} UTC"
