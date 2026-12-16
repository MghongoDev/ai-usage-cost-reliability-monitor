"""Page-token pagination for the simulator's usage and cost endpoints.

Both admin APIs count `limit` in buckets, with a default and a maximum that
depend on the bucket width, and hand back an opaque `next_page` token while
`has_more` is true. The simulator mirrors that so the collectors' page loops
run against something faithful.

Issue: #36.
"""

import base64
from typing import Any

from fastapi import HTTPException

# (default, maximum) buckets per page, by bucket width.
USAGE_PAGE_LIMITS: dict[str, tuple[int, int]] = {
    "1m": (60, 1440),
    "1h": (24, 168),
    "1d": (7, 31),
}
ANTHROPIC_COST_PAGE_LIMITS: dict[str, tuple[int, int]] = {"1d": (7, 31)}
OPENAI_COST_PAGE_LIMITS: dict[str, tuple[int, int]] = {"1d": (7, 180)}


def check_window(bucket_count: int, bucket_width: str, limits: dict[str, tuple[int, int]]) -> None:
    """Reject a window longer than the width's maximum, as the real APIs do (400)."""
    maximum = limits[bucket_width][1]
    if bucket_count > maximum:
        raise HTTPException(
            status_code=400,
            detail=f"window exceeds the {bucket_width} bucket limit of {maximum}",
        )


def page_size(limit: int | None, bucket_width: str, limits: dict[str, tuple[int, int]]) -> int:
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
