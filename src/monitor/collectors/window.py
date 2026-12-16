"""Window chunking: split a collect window so each request respects the bucket limit.

Both admin APIs cap how many buckets one request may cover, and the cap
depends on the bucket width. A window longer than the cap is split into
consecutive chunks of at most that many buckets. The limits come from
docs/api-notes-anthropic.md and docs/api-notes-openai.md.

The APIs snap a request's start to the start of its bucket, so the first
chunk starts at the bucket boundary at or before the window's start. Without
that, an unaligned 168-hour chunk would touch 169 hourly buckets and be
rejected.

Issue: #36. ADR: 0004.
"""

from datetime import UTC, datetime, timedelta

WIDTHS: dict[str, timedelta] = {
    "1m": timedelta(minutes=1),
    "1h": timedelta(hours=1),
    "1d": timedelta(days=1),
}

# Maximum buckets per request, by bucket width.
ANTHROPIC_USAGE_LIMITS: dict[str, int] = {"1m": 1440, "1h": 168, "1d": 31}
ANTHROPIC_COST_LIMITS: dict[str, int] = {"1d": 31}
OPENAI_USAGE_LIMITS: dict[str, int] = {"1m": 1440, "1h": 168, "1d": 31}
OPENAI_COST_LIMITS: dict[str, int] = {"1d": 180}


def floor_to_bucket(value: datetime, bucket_width: str) -> datetime:
    """The start of the UTC bucket of *bucket_width* that contains *value*."""
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    width = WIDTHS[bucket_width]
    return epoch + ((value - epoch) // width) * width


def chunk_window(
    start: datetime, end: datetime, bucket_width: str, limits: dict[str, int]
) -> list[tuple[datetime, datetime]]:
    """Split [start, end) into chunks of at most limits[bucket_width] buckets.

    The first chunk starts at the bucket boundary at or before *start*.
    """
    if bucket_width not in limits:
        raise ValueError(f"no bucket limit for width {bucket_width!r}; known: {list(limits)}")
    step = WIDTHS[bucket_width] * limits[bucket_width]
    chunks: list[tuple[datetime, datetime]] = []
    cursor = floor_to_bucket(start, bucket_width)
    while cursor < end:
        chunk_end = min(cursor + step, end)
        chunks.append((cursor, chunk_end))
        cursor = chunk_end
    return chunks


def to_datetime(value: str | int) -> datetime:
    """Accept Unix seconds or an RFC 3339 string; return an aware UTC datetime."""
    if isinstance(value, int):
        return datetime.fromtimestamp(value, tz=UTC)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def rfc3339(value: datetime) -> str:
    """Format as the RFC 3339 UTC string the Anthropic API takes."""
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
