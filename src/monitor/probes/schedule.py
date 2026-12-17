"""When a provider is due a probe.

The scheduler runs a cycle every 15 minutes, but probes cost money, so a
provider is probed only when its last stored probe is at least
PROBE_INTERVAL_MINUTES old. A provider with no stored probe is due.

Issue: #37. ADR: 0005.
"""

from datetime import datetime, timedelta

from sqlalchemy import Connection, text


def is_due(conn: Connection, provider: str, now: datetime, interval_minutes: int) -> bool:
    """True when *provider* has no probe newer than *interval_minutes* before *now*."""
    last = conn.execute(
        text("SELECT max(probed_at) FROM probe_result WHERE provider = :provider"),
        {"provider": provider},
    ).scalar_one()
    return last is None or now - last >= timedelta(minutes=interval_minutes)
