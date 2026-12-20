"""Whether recent cycles left data behind (#48, ADR-0015).

Every row carries the time it was fetched or probed, so the check asks for
rows from the last hour. In CI the database starts empty, so the rows can only
come from the cycle that just ran. In a lasting database, the check fails once
an hour has passed without data.
"""

from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.engine import Connection

WINDOW = timedelta(hours=1)

_QUERIES = {
    "usage rows": "SELECT EXISTS (SELECT FROM usage_fact"
    " WHERE provider = :provider AND fetched_at > :since)",
    "cost rows": "SELECT EXISTS (SELECT FROM cost_fact"
    " WHERE provider = :provider AND fetched_at > :since)",
    "successful probe": "SELECT EXISTS (SELECT FROM probe_result"
    " WHERE provider = :provider AND probed_at > :since AND outcome = 'ok')",
}


def missing_data(conn: Connection, providers: tuple[str, ...], now: datetime) -> list[str]:
    """One line for each kind of data a provider has none of. Empty means all is there."""
    return [
        f"{provider}: no {kind} in the last hour"
        for provider in providers
        for kind, query in _QUERIES.items()
        if not conn.execute(text(query), {"provider": provider, "since": now - WINDOW}).scalar_one()
    ]
