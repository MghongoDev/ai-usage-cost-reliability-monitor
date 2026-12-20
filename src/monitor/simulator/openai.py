"""OpenAI-shaped simulator endpoints.

Mirrors the real Admin API's shape: Unix-second timestamps, page envelope with
next_page cursor, limit counted in buckets, grouping by project_id and
api_key_id. Costs endpoint is daily-only with amount+currency and line_item
grouping. Oversized windows and limits are rejected with a 400.

Usage is drawn from the app's seed, then changed by the scenarios whose window
holds each bucket; a collector outage refuses usage and cost requests. A bill
is worked out from that same usage.

Issues: #36 (pagination and window limits), #38 (seed and scenarios),
#44 (bills). ADRs: 0004, 0010, 0013.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from monitor.simulator.billing import day_charges
from monitor.simulator.effects import apply_usage_effects
from monitor.simulator.outages import apply_collector_outage
from monitor.simulator.paging import (
    OPENAI_COST_PAGE_LIMITS,
    USAGE_PAGE_LIMITS,
    bucket_count,
    check_width,
    check_window,
    page_size,
    paginate,
)
from monitor.simulator.state import SimulatorState, simulator_state

openai_router = APIRouter()

_MODELS = ["gpt-4o", "gpt-4o-mini", "o3-mini"]
_PROJECTS = ["proj_01", "proj_02", "proj_03"]
_KEYS = ["key_01", "key_02", "key_03", "key_04"]


def _auth(authorization: str | None = Header(None)) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authorization: Bearer <key> required")


def _parse_ts(value: int) -> datetime:
    return datetime.fromtimestamp(value, tz=UTC)


def _activity_for(sim: SimulatorState, hour_utc: datetime) -> bool:
    """Deterministic pseudo-activity: business hours on weekdays, quiet nights."""
    rng = sim.rng(hour_utc, "active")
    hour = hour_utc.hour
    weekday = hour_utc.weekday()
    if weekday >= 5:
        return rng.random() < 0.15
    if 9 <= hour <= 17:
        return rng.random() < 0.85
    return rng.random() < 0.2


def key_row(sim: SimulatorState, hour: datetime, key: str) -> dict[str, Any]:
    """The usage one key reports for one hour, drawn from the seed."""
    return {
        "project_id": sim.rng(hour, f"{key}p").choice(_PROJECTS),
        "api_key_id": key,
        "model": sim.rng(hour, f"{key}m").choice(_MODELS),
        "input_uncached_tokens": sim.rng(hour, f"{key}u").randint(50, 500),
        "input_cached_tokens": sim.rng(hour, f"{key}c").randint(0, 200),
        "input_cache_write_tokens": sim.rng(hour, f"{key}cw").randint(0, 50),
        "output_tokens": sim.rng(hour, f"{key}o").randint(20, 200),
        "num_model_requests": sim.rng(hour, f"{key}r").randint(1, 20),
    }


def _unattributed_row(sim: SimulatorState, hour: datetime) -> dict[str, Any]:
    """Usage with no key carries a null api_key_id."""
    return {
        "project_id": sim.rng(hour, "up").choice(_PROJECTS),
        "api_key_id": None,
        "model": sim.rng(hour, "um").choice(_MODELS),
        "input_uncached_tokens": sim.rng(hour, "uu").randint(5, 50),
        "input_cached_tokens": 0,
        "input_cache_write_tokens": 0,
        "output_tokens": sim.rng(hour, "uo").randint(2, 20),
        "num_model_requests": 1,
    }


def _baseline(sim: SimulatorState, hour: datetime) -> list[dict[str, Any]]:
    """The clean usage for one hour: each active key, then unattributed usage."""
    if not _activity_for(sim, hour):
        return []
    results = [key_row(sim, hour, key) for key in _KEYS if sim.rng(hour, key).random() < 0.6]
    if sim.rng(hour, "unattr").random() < 0.3:
        results.append(_unattributed_row(sim, hour))
    return results


def _usage(sim: SimulatorState, hour: datetime) -> list[dict[str, Any]]:
    """The usage for one hour once the active scenarios have changed it."""
    return apply_usage_effects(sim, "openai", hour, _baseline(sim, hour), key_row)


@openai_router.get("/v1/organization/usage/completions")
def usage_completions(
    start_time: int = Query(...),
    end_time: int | None = Query(None),
    bucket_width: str = Query("1h"),
    group_by: list[str] = Query(["project_id", "api_key_id", "model"]),
    page: str | None = Query(None),
    limit: int | None = Query(None),
    authorization: str | None = Header(None),
    sim: SimulatorState = Depends(simulator_state),
) -> dict[str, Any]:
    _auth(authorization)
    apply_collector_outage(sim, "openai")
    check_width(bucket_width, USAGE_PAGE_LIMITS)

    start = _parse_ts(start_time)
    end = _parse_ts(end_time) if end_time else start + timedelta(hours=1)
    check_window(bucket_count(start, end, bucket_width), bucket_width, USAGE_PAGE_LIMITS)
    size = page_size(limit, bucket_width, USAGE_PAGE_LIMITS)

    step = {"1m": timedelta(minutes=1), "1h": timedelta(hours=1), "1d": timedelta(days=1)}[
        bucket_width
    ]
    buckets = []
    cursor = start
    while cursor < end:
        bucket_end = cursor + step
        results = _usage(sim, cursor)
        buckets.append(
            {
                "start_time": int(cursor.timestamp()),
                "end_time": int(bucket_end.timestamp()),
                "results": results,
            }
        )
        cursor = bucket_end

    return {"object": "page", **paginate(buckets, size, page)}


@openai_router.get("/v1/organization/costs")
def costs(
    start_time: int = Query(...),
    end_time: int | None = Query(None),
    bucket_width: str = Query("1d"),
    group_by: list[str] = Query(["project_id", "line_item"]),
    page: str | None = Query(None),
    limit: int | None = Query(None),
    authorization: str | None = Header(None),
    sim: SimulatorState = Depends(simulator_state),
) -> dict[str, Any]:
    _auth(authorization)
    apply_collector_outage(sim, "openai")
    if bucket_width != "1d":
        raise HTTPException(status_code=400, detail="costs only supports bucket_width=1d")

    start = _parse_ts(start_time)
    end = _parse_ts(end_time) if end_time else start + timedelta(days=1)
    check_window(bucket_count(start, end, "1d"), "1d", OPENAI_COST_PAGE_LIMITS)
    size = page_size(limit, "1d", OPENAI_COST_PAGE_LIMITS)

    buckets = []
    cursor = start
    while cursor < end:
        bucket_end = cursor + timedelta(days=1)
        results = [
            {
                "project_id": charge.scope,
                "line_item": f"{charge.model}, {charge.token_type}",
                "amount": {"value": f"{charge.usd:f}", "currency": "USD"},
                "quantity": charge.tokens,
            }
            for charge in day_charges(sim, cursor, _usage, "project_id", unknown_model_as="gpt-4o")
        ]
        buckets.append(
            {
                "start_time": int(cursor.timestamp()),
                "end_time": int(bucket_end.timestamp()),
                "results": results,
            }
        )
        cursor = bucket_end

    return {"object": "page", **paginate(buckets, size, page)}


@openai_router.get("/v1/organization/projects")
def list_projects(
    after: str | None = Query(None),
    limit: int = Query(100, le=100),
    include_archived: bool = Query(False),
    authorization: str | None = Header(None),
) -> dict[str, Any]:
    _auth(authorization)
    return {
        "object": "list",
        "data": [
            {
                "id": project_id,
                "name": f"Project {i + 1}",
                "status": "active",
                "created_at": 1729000000,
                "archived": False,
            }
            for i, project_id in enumerate(_PROJECTS)
        ],
        "first_id": _PROJECTS[0],
        "last_id": _PROJECTS[-1],
    }


@openai_router.get("/v1/organization/projects/{project_id}/api_keys")
def list_project_api_keys(
    project_id: str,
    authorization: str | None = Header(None),
) -> dict[str, Any]:
    _auth(authorization)
    return {
        "object": "list",
        "data": [
            {
                "id": f"key_{i:02d}",
                "name": f"Key {i}",
                "status": "active",
                "owner_project_access": True,
                "redacted_value": f"sk-...{i:04d}",
                "last_used_at": "2026-10-14T00:00:00Z",
                "expires_at": None,
                "owner": {"type": "user", "id": "user_01"},
            }
            for i in range(1, 5)
        ],
        "first_id": "key_01",
        "last_id": "key_04",
    }
