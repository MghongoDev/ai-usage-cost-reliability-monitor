"""Inventory rules: new keys and models, dormant keys and unused keys.

Issue #41, ADR-0007. Each rule reads usage history as well as the key
inventory.

A key is seen at the earliest of its provider creation time, its first key
inventory fetch and its first hourly usage row; a model is seen at its first
hourly usage row. Creation time counts because a backfill writes usage but
no inventory, so the first fetch after it lists keys that are months old.
The monitor has watched a provider since its first stored inventory fetch or
hourly usage row; a creation time is not stored data, so it does not count.

- new_entity_rule: a key or model first seen within the last `window`. The
  provider must have been watched since before the window: on an empty
  database the first collection sees every key at once, and none is new.
- dormant_key_rule: a key whose earliest hourly usage in the last `window`
  follows at least `dormant_after` with no usage. The key must have been seen,
  and the provider watched, since before that quiet stretch began.
- unused_key: an active key in the latest inventory snapshot, first seen more
  than `unused_after` ago, with no hourly usage for that long. A key with no
  status counts as active, because OpenAI project keys carry none. The
  provider must have been watched for `unused_after`.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text

from monitor.rules.config import parse_duration
from monitor.rules.engine import Finding
from monitor.rules.governance import LATEST_KEYS

DEFAULT_WINDOW = "24h"
DEFAULT_DORMANT_AFTER = "14d"
DEFAULT_UNUSED_AFTER = "14d"


def _key_first_seen(alias: str) -> str:
    """SQL for when the key in row *alias* was first seen."""
    return f"""least(
        (SELECT least(min(seen_k.fetched_at), min(seen_k.created_at))
         FROM key_inventory seen_k
         WHERE seen_k.provider = {alias}.provider AND seen_k.api_key_id = {alias}.api_key_id),
        (SELECT min(seen_u.bucket_start) FROM usage_fact seen_u
         WHERE seen_u.provider = {alias}.provider AND seen_u.api_key_id = {alias}.api_key_id
           AND seen_u.bucket_width = '1h'))"""


def _key_last_used(alias: str, before: str) -> str:
    """SQL for the key's last hourly usage row that starts before *before*."""
    return f"""(SELECT max(seen_u.bucket_start) FROM usage_fact seen_u
        WHERE seen_u.provider = {alias}.provider AND seen_u.api_key_id = {alias}.api_key_id
          AND seen_u.bucket_width = '1h' AND seen_u.bucket_start < {before})"""


def _watched_since(alias: str) -> str:
    """SQL for the provider's first stored inventory fetch or hourly usage row."""
    return f"""least(
        (SELECT min(seen_k.fetched_at) FROM key_inventory seen_k
         WHERE seen_k.provider = {alias}.provider),
        (SELECT min(seen_u.bucket_start) FROM usage_fact seen_u
         WHERE seen_u.provider = {alias}.provider AND seen_u.bucket_width = '1h'))"""


_NEW = f"""
WITH keys AS (
    SELECT provider, api_key_id, min(scope_id) AS scope_id
    FROM (
        SELECT provider, api_key_id, scope_id FROM key_inventory
        UNION ALL
        SELECT provider, api_key_id, scope_id FROM usage_fact
        WHERE bucket_width = '1h' AND api_key_id IS NOT NULL
    ) rows
    GROUP BY provider, api_key_id
),
entities AS (
    SELECT 'key' AS kind, k.provider, k.api_key_id AS id,
           {_key_first_seen("k")} AS first_seen, k.scope_id
    FROM keys k
    UNION ALL
    SELECT 'model', provider, model, min(bucket_start), min(scope_id)
    FROM usage_fact
    WHERE bucket_width = '1h' AND model IS NOT NULL
    GROUP BY provider, model
)
SELECT e.kind, e.provider, e.id, e.first_seen, e.scope_id,
       {_watched_since("e")} AS watched_since
FROM entities e
WHERE e.first_seen >= :since AND e.first_seen <= :now
ORDER BY e.kind, e.provider, e.id
"""

_WOKEN = f"""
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
       {_key_last_used("w", "w.woke")} AS last_used,
       {_key_first_seen("w")} AS first_seen,
       {_watched_since("w")} AS watched_since
FROM woken w
ORDER BY w.provider, w.api_key_id
"""

_LISTED = f"""
SELECT k.provider, k.api_key_id, k.scope_id,
       {_key_last_used("k", "'infinity'")} AS last_used,
       {_key_first_seen("k")} AS first_seen,
       {_watched_since("k")} AS watched_since
FROM ({LATEST_KEYS}) k
WHERE k.status IS NULL OR k.status = 'active'
ORDER BY k.provider, k.api_key_id
"""


def new_entity_rule(conn: Connection, params: dict[str, Any], now: datetime) -> list[Finding]:
    """One finding per key or model first seen within the last `window`."""
    since = now - parse_duration(str(params.get("window", DEFAULT_WINDOW)))
    rows = conn.execute(text(_NEW), {"since": since, "now": now}).fetchall()

    findings = []
    for row in rows:
        if row.watched_since >= since:
            continue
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


def unused_key(conn: Connection, params: dict[str, Any], now: datetime) -> list[Finding]:
    """One finding per active key with no hourly usage for `unused_after`."""
    setting = str(params.get("unused_after", DEFAULT_UNUSED_AFTER))
    cutoff = now - parse_duration(setting)
    rows = conn.execute(text(_LISTED)).fetchall()

    findings = []
    for row in rows:
        if row.watched_since > cutoff or row.first_seen > cutoff:
            continue
        if row.last_used is not None and row.last_used >= cutoff:
            continue
        last = "never used" if row.last_used is None else f"last used {_utc(row.last_used, now)}"
        findings.append(
            Finding(
                subject=f"{row.provider}:{row.api_key_id}",
                detail=(
                    f"Key {row.api_key_id} on {row.provider} has had no usage for at "
                    f"least {_describe(setting)}; {last}"
                ),
                provider=row.provider,
                scope_id=row.scope_id,
                api_key_id=row.api_key_id,
                amount="1 key",
            )
        )
    return findings


def _describe(setting: str) -> str:
    """`14d` reads as `14 days`; any other duration reads as written."""
    duration = parse_duration(setting)
    if duration >= timedelta(days=1) and duration % timedelta(days=1) == timedelta(0):
        return f"{duration.days} days"
    return setting


def _utc(moment: datetime, now: datetime) -> str:
    """Format a database time in the time zone of *now*, which is UTC."""
    return f"{moment.astimezone(now.tzinfo):%Y-%m-%d %H:%M} UTC"
