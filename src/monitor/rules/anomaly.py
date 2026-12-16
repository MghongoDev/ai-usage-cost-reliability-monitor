"""The usage anomaly rule: a robust z-score per key (issue #40, ADR-0006).

Each evaluation scores every key's last completed hourly bucket, never the
hour still filling. A key's volume is its total tokens in the hour, summed
over models and scopes, so Anthropic rows with no request count are scored.
The baseline is the same hour of week in each of the previous weeks; it never
includes the bucket being scored. Providers store no row for an idle hour, so
a baseline hour with no row counts as 0 tokens, unless it comes before the
key's first hourly row. The score uses the median and MAD, so one
past spike in the baseline does not hide the next one.

A key is a finding when its hour has at least `min_tokens` tokens and scores
at least `threshold`. The subject is provider plus key, so a spike over
several hours stays one alert (ADR-0003). Usage with no key is not scored.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text

from monitor.rules.engine import Finding

# Scale that makes the MAD comparable to a standard deviation.
MAD_SCALE = 0.6745
# The MAD is floored at this fraction of the median, and at MIN_MAD, so a flat
# baseline still scores a spike instead of dividing by zero (ADR-0006).
MAD_FLOOR_FRACTION = 0.05
MIN_MAD = 1.0
# Fewer baseline points than this gives no score.
MIN_BASELINE_POINTS = 3

DEFAULT_THRESHOLD = 3.5
DEFAULT_MIN_TOKENS = 1000
DEFAULT_BASELINE_WEEKS = 4


def robust_z(value: float, baseline: list[float]) -> float | None:
    """Score *value* against *baseline* with the median and MAD.

    Returns None when the baseline has fewer than MIN_BASELINE_POINTS points.
    One past spike in the baseline barely moves the median or the MAD, so it
    does not hide the next one.
    """
    if len(baseline) < MIN_BASELINE_POINTS:
        return None
    median = statistics.median(baseline)
    mad = statistics.median(abs(v - median) for v in baseline)
    mad = max(mad, MAD_FLOOR_FRACTION * median, MIN_MAD)
    return MAD_SCALE * (value - median) / mad


def last_completed_hour(now: datetime) -> datetime:
    """The start of the last UTC hourly bucket that ended at or before *now*.

    *now* is moved to UTC first, so a time zone with a half-hour offset cannot
    shift the bucket boundary.
    """
    hour = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    return hour - timedelta(hours=1)


def _first_seen(conn: Connection, keys: list[tuple[str, str]]) -> dict[tuple[str, str], datetime]:
    """The start of each key's earliest hourly usage row.

    Only hourly rows count: a daily row starts at 00:00, so it would mark the
    key as seen up to 23 hours before it was used.
    """
    if not keys:
        return {}
    rows = conn.execute(
        text(
            """
            SELECT provider, api_key_id, min(bucket_start) AS first_seen
            FROM usage_fact
            WHERE bucket_width = '1h'
              AND (provider, api_key_id) IN (
                SELECT * FROM unnest(CAST(:providers AS text[]), CAST(:keys AS text[]))
            )
            GROUP BY provider, api_key_id
            """
        ),
        {"providers": [p for p, _ in keys], "keys": [k for _, k in keys]},
    ).fetchall()
    return {(r.provider, r.api_key_id): r.first_seen for r in rows}


def _baseline(
    stored: dict[datetime, float], hours: list[datetime], first_seen: datetime
) -> list[float]:
    """A key's tokens in each baseline hour since it was first seen.

    Providers store no row for an idle hour, so a baseline hour with no row
    counts as 0 tokens once the key has been seen. Hours before the key's
    first hourly row are not baseline points (ADR-0006).
    """
    return [stored.get(hour, 0.0) for hour in hours if hour >= first_seen]


def robust_z_rule(conn: Connection, params: dict[str, Any], now: datetime) -> list[Finding]:
    """One finding per key whose last completed hour is an upward anomaly."""
    threshold = float(params.get("threshold", DEFAULT_THRESHOLD))
    min_tokens = int(params.get("min_tokens", DEFAULT_MIN_TOKENS))
    weeks = int(params.get("baseline_weeks", DEFAULT_BASELINE_WEEKS))

    scored = last_completed_hour(now)
    hours = [scored - timedelta(weeks=w) for w in range(weeks + 1)]
    rows = conn.execute(
        text(
            """
            SELECT provider, api_key_id, bucket_start, min(scope_id) AS scope_id,
                   sum(input_uncached + input_cached + cache_creation + output_tokens)
                       AS tokens
            FROM usage_fact
            WHERE bucket_width = '1h'
              AND api_key_id IS NOT NULL
              AND bucket_start = ANY(:hours)
            GROUP BY provider, api_key_id, bucket_start
            """
        ),
        {"hours": hours},
    ).fetchall()

    # Per key: tokens in the scored hour, and tokens in each past hour that has
    # a row. A key used in more than one scope reports the first scope id in
    # sort order, for the alert to name.
    scored_hour: dict[tuple[str, str], tuple[int, str | None]] = {}
    past_hours: dict[tuple[str, str], dict[datetime, float]] = defaultdict(dict)
    for row in rows:
        key = (row.provider, row.api_key_id)
        if row.bucket_start == scored:
            if row.tokens >= min_tokens:
                scored_hour[key] = (int(row.tokens), row.scope_id)
        else:
            past_hours[key][row.bucket_start] = float(row.tokens)
    first_seen = _first_seen(conn, list(scored_hour))

    findings = []
    for key, (tokens, scope_id) in sorted(scored_hour.items()):
        provider, api_key_id = key
        baseline = _baseline(past_hours[key], hours[1:], first_seen[key])
        z = robust_z(tokens, baseline)
        if z is None or z < threshold:
            continue
        median = statistics.median(baseline)
        findings.append(
            Finding(
                subject=f"{provider}:{api_key_id}",
                detail=(
                    f"Key {api_key_id} used {tokens} tokens in the hour from "
                    f"{scored:%Y-%m-%d %H:%M} UTC, anomaly score {z:.1f} against a "
                    f"baseline median {median:g} tokens over {len(baseline)} weeks"
                ),
                provider=provider,
                scope_id=scope_id,
                api_key_id=api_key_id,
                amount=f"{tokens} tokens",
            )
        )
    return findings
