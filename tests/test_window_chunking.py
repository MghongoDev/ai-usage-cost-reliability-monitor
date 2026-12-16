"""Window chunking respects each provider's per-width bucket limit (#36).

Expected chunk boundaries are literals worked out from the limits in
docs/api-notes-anthropic.md and docs/api-notes-openai.md, not recomputed the
way the code does it.
"""

from datetime import UTC, datetime

import pytest

from monitor.collectors.window import (
    ANTHROPIC_COST_LIMITS,
    ANTHROPIC_USAGE_LIMITS,
    OPENAI_COST_LIMITS,
    OPENAI_USAGE_LIMITS,
    chunk_window,
)


def ts(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


USAGE_LIMITS = [
    pytest.param(ANTHROPIC_USAGE_LIMITS, id="anthropic"),
    pytest.param(OPENAI_USAGE_LIMITS, id="openai"),
]


@pytest.mark.parametrize("limits", USAGE_LIMITS)
def test_1m_window_splits_at_24_hours(limits) -> None:
    chunks = chunk_window(ts("2026-10-01T00:00"), ts("2026-10-03T06:00"), "1m", limits)
    assert chunks == [
        (ts("2026-10-01T00:00"), ts("2026-10-02T00:00")),
        (ts("2026-10-02T00:00"), ts("2026-10-03T00:00")),
        (ts("2026-10-03T00:00"), ts("2026-10-03T06:00")),
    ]


@pytest.mark.parametrize("limits", USAGE_LIMITS)
def test_1h_window_splits_at_7_days(limits) -> None:
    chunks = chunk_window(ts("2026-10-01T00:00"), ts("2026-10-11T00:00"), "1h", limits)
    assert chunks == [
        (ts("2026-10-01T00:00"), ts("2026-10-08T00:00")),
        (ts("2026-10-08T00:00"), ts("2026-10-11T00:00")),
    ]


@pytest.mark.parametrize("limits", USAGE_LIMITS)
def test_1d_window_splits_at_31_days(limits) -> None:
    chunks = chunk_window(ts("2026-08-01T00:00"), ts("2026-10-15T00:00"), "1d", limits)
    assert chunks == [
        (ts("2026-08-01T00:00"), ts("2026-09-01T00:00")),
        (ts("2026-09-01T00:00"), ts("2026-10-02T00:00")),
        (ts("2026-10-02T00:00"), ts("2026-10-15T00:00")),
    ]


def test_anthropic_cost_report_splits_at_31_days() -> None:
    chunks = chunk_window(
        ts("2026-08-01T00:00"), ts("2026-09-10T00:00"), "1d", ANTHROPIC_COST_LIMITS
    )
    assert chunks == [
        (ts("2026-08-01T00:00"), ts("2026-09-01T00:00")),
        (ts("2026-09-01T00:00"), ts("2026-09-10T00:00")),
    ]


def test_openai_costs_split_at_180_days() -> None:
    chunks = chunk_window(ts("2026-01-01T00:00"), ts("2026-08-01T00:00"), "1d", OPENAI_COST_LIMITS)
    assert chunks == [
        (ts("2026-01-01T00:00"), ts("2026-06-30T00:00")),
        (ts("2026-06-30T00:00"), ts("2026-08-01T00:00")),
    ]


def test_window_within_the_limit_is_one_chunk() -> None:
    chunks = chunk_window(
        ts("2026-10-14T00:00"), ts("2026-10-16T00:00"), "1h", ANTHROPIC_USAGE_LIMITS
    )
    assert chunks == [(ts("2026-10-14T00:00"), ts("2026-10-16T00:00"))]


def test_empty_window_has_no_chunks() -> None:
    t = ts("2026-10-14T00:00")
    assert chunk_window(t, t, "1h", ANTHROPIC_USAGE_LIMITS) == []


def test_width_without_a_limit_is_rejected() -> None:
    with pytest.raises(ValueError, match="1h"):
        chunk_window(ts("2026-10-01T00:00"), ts("2026-10-02T00:00"), "1h", OPENAI_COST_LIMITS)


def test_unaligned_start_is_floored_to_the_bucket_boundary() -> None:
    # The APIs snap starting_at to the bucket start, so an unaligned 168-hour
    # chunk would span 169 buckets and be rejected.
    chunks = chunk_window(
        ts("2026-10-01T00:30"), ts("2026-10-09T00:30"), "1h", ANTHROPIC_USAGE_LIMITS
    )
    assert chunks == [
        (ts("2026-10-01T00:00"), ts("2026-10-08T00:00")),
        (ts("2026-10-08T00:00"), ts("2026-10-09T00:30")),
    ]


def test_daily_chunks_start_at_utc_midnight() -> None:
    chunks = chunk_window(
        ts("2026-10-01T13:45"), ts("2026-10-03T08:00"), "1d", ANTHROPIC_USAGE_LIMITS
    )
    assert chunks == [(ts("2026-10-01T00:00"), ts("2026-10-03T08:00"))]
