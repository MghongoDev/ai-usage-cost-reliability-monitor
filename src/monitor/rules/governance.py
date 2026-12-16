"""Governance rules over each provider's latest key inventory snapshot.

Using only the latest snapshot means a renamed, revoked or deleted key stops
matching, so its alert can resolve.

- governance_naming: a key's name breaks the naming pattern (#39, ADR-0003).
- key_owner: a key has no owner, or a blank one (#41, ADR-0007).
- unused_key: an active key created more than `unused_after` ago has had no
  hourly usage for that long (#41, ADR-0007). A key with no status counts as
  active, because OpenAI project keys carry none. The rule waits until the
  provider has `unused_after` of stored usage, so a new monitor does not
  report every key.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

from monitor.rules.config import parse_duration
from monitor.rules.engine import Finding

DEFAULT_PATTERN = r"^[a-z0-9_-]+$"
DEFAULT_UNUSED_AFTER = "14d"

# Each provider's keys in its latest key inventory snapshot.
_LATEST_KEYS = """
SELECT k.*
FROM key_inventory k
JOIN (
    SELECT provider, max(snapshot_date) AS latest
    FROM key_inventory
    GROUP BY provider
) l ON l.provider = k.provider AND l.latest = k.snapshot_date
"""


def governance_naming(conn: Connection, params: dict[str, Any], now: datetime) -> list[Finding]:
    """One finding per key in the latest inventory whose name breaks the pattern."""
    pattern = params.get("pattern", DEFAULT_PATTERN)
    convention = re.compile(pattern)
    rows = conn.execute(
        text(f"SELECT * FROM ({_LATEST_KEYS}) k ORDER BY k.provider, k.api_key_id")
    ).fetchall()

    findings = []
    for row in rows:
        if row.name is not None and convention.fullmatch(row.name):
            continue
        shown = "no name" if row.name is None else f"name {row.name!r}"
        findings.append(
            Finding(
                subject=f"{row.provider}:{row.api_key_id}",
                detail=f"Key {row.api_key_id} has {shown}, which does not match {pattern}",
                provider=row.provider,
                scope_id=row.scope_id,
                api_key_id=row.api_key_id,
                amount="1 key",
            )
        )
    return findings


def unused_key(conn: Connection, params: dict[str, Any], now: datetime) -> list[Finding]:
    """One finding per active key with no hourly usage for `unused_after`."""
    unused_after = parse_duration(str(params.get("unused_after", DEFAULT_UNUSED_AFTER)))
    cutoff = now - unused_after
    rows = conn.execute(
        text(
            f"""
            SELECT k.provider, k.api_key_id, k.scope_id,
                   coalesce(k.created_at,
                            (SELECT min(f.fetched_at) FROM key_inventory f
                             WHERE f.provider = k.provider
                               AND f.api_key_id = k.api_key_id)) AS created,
                   (SELECT max(u.bucket_start) FROM usage_fact u
                    WHERE u.provider = k.provider AND u.api_key_id = k.api_key_id
                      AND u.bucket_width = '1h') AS last_used,
                   (SELECT min(u.bucket_start) FROM usage_fact u
                    WHERE u.provider = k.provider
                      AND u.bucket_width = '1h') AS watched_since
            FROM ({_LATEST_KEYS}) k
            WHERE k.status IS NULL OR k.status = 'active'
            ORDER BY k.provider, k.api_key_id
            """
        )
    ).fetchall()

    findings = []
    for row in rows:
        if row.watched_since is None or row.watched_since > cutoff:
            continue
        if row.created > cutoff:
            continue
        if row.last_used is not None and row.last_used >= cutoff:
            continue
        last = (
            "never used"
            if row.last_used is None
            else f"last used {row.last_used.astimezone(now.tzinfo):%Y-%m-%d %H:%M} UTC"
        )
        findings.append(
            Finding(
                subject=f"{row.provider}:{row.api_key_id}",
                detail=(
                    f"Key {row.api_key_id} on {row.provider} has had no usage for at "
                    f"least {unused_after.days} days; {last}"
                ),
                provider=row.provider,
                scope_id=row.scope_id,
                api_key_id=row.api_key_id,
                amount="1 key",
            )
        )
    return findings


def key_owner(conn: Connection, params: dict[str, Any], now: datetime) -> list[Finding]:
    """One finding per key in the latest inventory with no owner."""
    rows = conn.execute(
        text(
            f"""
            SELECT k.provider, k.api_key_id, k.scope_id
            FROM ({_LATEST_KEYS}) k
            WHERE k.owner IS NULL OR trim(k.owner) = ''
            ORDER BY k.provider, k.api_key_id
            """
        )
    ).fetchall()
    return [
        Finding(
            subject=f"{row.provider}:{row.api_key_id}",
            detail=f"Key {row.api_key_id} on {row.provider} has no owner",
            provider=row.provider,
            scope_id=row.scope_id,
            api_key_id=row.api_key_id,
            amount="1 key",
        )
        for row in rows
    ]
