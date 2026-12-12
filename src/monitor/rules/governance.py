"""Governance rule: API key names must follow the naming convention (issue #39, ADR-0003).

Reads each provider's latest key inventory snapshot and returns one finding
per key whose name does not match the configured pattern. Using only the
latest snapshot means a renamed or deleted key stops matching, so its alert
can resolve. The owner rule belongs to #41.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

from monitor.rules.engine import Finding

DEFAULT_PATTERN = r"^[a-z0-9_-]+$"


def governance_naming(conn: Connection, params: dict[str, Any], now: datetime) -> list[Finding]:
    """One finding per key in the latest inventory whose name breaks the pattern."""
    pattern = params.get("pattern", DEFAULT_PATTERN)
    convention = re.compile(pattern)
    rows = conn.execute(
        text(
            """
            SELECT k.provider, k.api_key_id, k.scope_id, k.name
            FROM key_inventory k
            JOIN (
                SELECT provider, max(snapshot_date) AS latest
                FROM key_inventory
                GROUP BY provider
            ) l ON l.provider = k.provider AND l.latest = k.snapshot_date
            ORDER BY k.provider, k.api_key_id
            """
        )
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
