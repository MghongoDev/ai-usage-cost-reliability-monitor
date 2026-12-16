"""Governance rules over each provider's latest key inventory snapshot.

Using only the latest snapshot means a renamed, revoked or deleted key stops
matching, so its alert can resolve.

- governance_naming: a key's name breaks the naming pattern (#39, ADR-0003).
- key_owner: a key has no owner, or a blank one (#41, ADR-0007).

The unused key rule reads usage history too, so it lives in
monitor.rules.inventory.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

from monitor.rules.engine import Finding

DEFAULT_PATTERN = r"^[a-z0-9_-]+$"

# Each provider's keys in its latest key inventory snapshot.
LATEST_KEYS = """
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
        text(f"SELECT * FROM ({LATEST_KEYS}) k ORDER BY k.provider, k.api_key_id")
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


def key_owner(conn: Connection, params: dict[str, Any], now: datetime) -> list[Finding]:
    """One finding per key in the latest inventory with no owner."""
    rows = conn.execute(
        text(
            f"""
            SELECT k.provider, k.api_key_id, k.scope_id
            FROM ({LATEST_KEYS}) k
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
