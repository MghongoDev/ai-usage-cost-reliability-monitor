"""When a provider is due a probe.

The scheduler runs a cycle every 15 minutes, but probes cost money, so a
provider is probed only once its last stored probe is PROBE_INTERVAL_MINUTES
old. A provider with no stored probe is due.

A probe's stored time is later than the start of its cycle, because of jitter
and the probes sent before it. LATE_ALLOWANCE keeps that delay from making
the next cycle skip its probe.

Issues: #37, #45 (a probe every cycle). ADR: 0005.
"""

from datetime import datetime, timedelta

from sqlalchemy import Connection, text

LATE_ALLOWANCE = timedelta(minutes=5)


def is_due(conn: Connection, provider: str, now: datetime, interval_minutes: int) -> bool:
    """True when *provider*'s last probe is *interval_minutes* old, give or take a late start."""
    last = conn.execute(
        text("SELECT max(probed_at) FROM probe_result WHERE provider = :provider"),
        {"provider": provider},
    ).scalar_one()
    return last is None or now - last >= timedelta(minutes=interval_minutes) - LATE_ALLOWANCE
