"""Page-token pagination for the simulator's usage and cost endpoints.

Both admin APIs count `limit` in buckets, with a default and a maximum that
depend on the bucket width, and hand back an opaque `next_page` token while
`has_more` is true. The simulator mirrors that so the collectors' page loops
run against something faithful.

The simulator keeps its own copy of the limits rather than importing the
collectors' table: it stands in for the provider, so a collector bug in the
limits must not be able to loosen the simulator's checks.

Issue: #36. ADR: 0004.
"""

import base64
import math
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from fastapi import HTTPException


class PageLimit(NamedTuple):
    """Buckets per page for one bucket width."""

    default: int
    maximum: int


USAGE_PAGE_LIMITS: dict[str, PageLimit] = {
    "1m": PageLimit(60, 1440),
    "1h": PageLimit(24, 168),
    "1d": PageLimit(7, 31),
}
ANTHROPIC_COST_PAGE_LIMITS: dict[str, PageLimit] = {"1d": PageLimit(7, 31)}
OPENAI_COST_PAGE_LIMITS: dict[str, PageLimit] = {"1d": PageLimit(7, 180)}

STEPS: dict[str, timedelta] = {
    "1m": timedelta(minutes=1),
    "1h": timedelta(hours=1),
    "1d": timedelta(days=1),
}


def check_width(bucket_width: str, limits: dict[str, PageLimit]) -> None:
    """Reject a bucket width the endpoint does not support (400)."""
    if bucket_width not in limits:
        raise HTTPException(
            status_code=400, detail=f"bucket_width must be one of {', '.join(limits)}"
        )


def bucket_count(start: datetime, end: datetime, bucket_width: str) -> int:
    """How many buckets [start, end) touches once start snaps to its bucket boundary."""
    epoch = datetime(1970, 1, 1, tzinfo=start.tzinfo)
    step = STEPS[bucket_width]
    snapped = epoch + ((start - epoch) // step) * step
    return math.ceil((end - snapped) / step)


def check_window(count: int, bucket_width: str, limits: dict[str, PageLimit]) -> None:
    """Reject a window longer than the width's maximum, as the real APIs do (400)."""
    maximum = limits[bucket_width].maximum
    if count > maximum:
        raise HTTPException(
            status_code=400,
            detail=f"window exceeds the {bucket_width} bucket limit of {maximum}",
        )


def page_size(limit: int | None, bucket_width: str, limits: dict[str, PageLimit]) -> int:
    """The page size for *limit*: the width's default when unset, 400 when out of range."""
    default, maximum = limits[bucket_width]
    if limit is None:
        return default
    if not 1 <= limit <= maximum:
        raise HTTPException(
            status_code=400, detail=f"limit for {bucket_width} must be 1 to {maximum}"
        )
    return limit


def _encode(offset: int) -> str:
    return "page_" + base64.urlsafe_b64encode(str(offset).encode()).decode()


def _decode(token: str) -> int:
    try:
        return int(base64.urlsafe_b64decode(token.removeprefix("page_")).decode())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="invalid page token") from exc


def paginate(buckets: list[dict[str, Any]], size: int, page: str | None) -> dict[str, Any]:
    """Slice *buckets* into one page and add has_more and next_page."""
    offset = _decode(page) if page else 0
    end = offset + size
    has_more = end < len(buckets)
    return {
        "data": buckets[offset:end],
        "has_more": has_more,
        "next_page": _encode(end) if has_more else None,
    }
