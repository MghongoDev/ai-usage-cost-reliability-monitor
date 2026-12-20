"""Anthropic-shaped simulator endpoints.

Mirrors the real Admin API's awkward parts so the collector is exercised
against something faithful: auth headers, per-bucket-width window limits,
page-token pagination, empty buckets for idle intervals, and null dimensions
for console/default-scope usage.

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
from monitor.simulator.constants import VERSION
from monitor.simulator.effects import apply_usage_effects
from monitor.simulator.outages import apply_collector_outage
from monitor.simulator.paging import (
    ANTHROPIC_COST_PAGE_LIMITS,
    USAGE_PAGE_LIMITS,
    bucket_count,
    check_width,
    check_window,
    page_size,
    paginate,
)
from monitor.simulator.state import SimulatorState, simulator_state

anthropic_router = APIRouter()

_MODELS = ["claude-opus-5-5", "claude-sonnet-5", "claude-haiku-5-5"]
_WORKSPACES = ["wrkspc_01", "wrkspc_02", "wrkspc_03"]
_KEYS = ["apikey_01", "apikey_02", "apikey_03", "apikey_04"]


def _auth(
    x_api_key: str | None = Header(None), anthropic_version: str | None = Header(None)
) -> None:
    if not x_api_key:
        raise HTTPException(status_code=401, detail="x-api-key header required")
    if anthropic_version != VERSION:
        raise HTTPException(status_code=400, detail=f"anthropic-version must be {VERSION}")


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def _activity_for(sim: SimulatorState, hour_utc: datetime) -> bool:
    """Deterministic pseudo-activity: business hours on weekdays, quiet nights."""
    rng = sim.rng(hour_utc, "active")
    hour = hour_utc.hour
    weekday = hour_utc.weekday()
    if weekday >= 5:  # weekend
        return rng.random() < 0.15
    if 9 <= hour <= 17:  # business hours
        return rng.random() < 0.85
    return rng.random() < 0.2


def key_row(sim: SimulatorState, hour: datetime, key: str) -> dict[str, Any]:
    """The usage one key reports for one hour, drawn from the seed."""
    return {
        "api_key_id": key,
        "workspace_id": sim.rng(hour, f"{key}s").choice(_WORKSPACES),
        "model": sim.rng(hour, f"{key}m").choice(_MODELS),
        "uncached_input_tokens": sim.rng(hour, f"{key}u").randint(50, 500),
        "cache_read_input_tokens": sim.rng(hour, f"{key}c").randint(0, 200),
        "output_tokens": sim.rng(hour, f"{key}o").randint(20, 200),
        "cache_creation": {
            "ephemeral_5m_input_tokens": sim.rng(hour, f"{key}c5").randint(0, 50),
            "ephemeral_1h_input_tokens": sim.rng(hour, f"{key}c1").randint(0, 20),
        },
        "server_tool_use": {"web_search_requests": 0},
    }


def _console_row(sim: SimulatorState, hour: datetime) -> dict[str, Any]:
    """Console usage carries a null api_key_id."""
    return {
        "api_key_id": None,
        "workspace_id": sim.rng(hour, "cs").choice(_WORKSPACES),
        "model": sim.rng(hour, "cm").choice(_MODELS),
        "uncached_input_tokens": sim.rng(hour, "cu").randint(5, 50),
        "cache_read_input_tokens": 0,
        "output_tokens": sim.rng(hour, "co").randint(2, 20),
        "cache_creation": {
            "ephemeral_5m_input_tokens": 0,
            "ephemeral_1h_input_tokens": 0,
        },
    }


def _baseline(sim: SimulatorState, hour: datetime) -> list[dict[str, Any]]:
    """The clean usage for one hour: each active key, then console usage."""
    if not _activity_for(sim, hour):
        return []
    results = [key_row(sim, hour, key) for key in _KEYS if sim.rng(hour, key).random() < 0.6]
    if sim.rng(hour, "console").random() < 0.3:
        results.append(_console_row(sim, hour))
    return results


def _usage(sim: SimulatorState, hour: datetime) -> list[dict[str, Any]]:
    """The usage for one hour once the active scenarios have changed it."""
    return apply_usage_effects(sim, "anthropic", hour, _baseline(sim, hour), key_row)


@anthropic_router.get("/v1/organizations/usage_report/messages")
def usage_report_messages(
    starting_at: str = Query(...),
    ending_at: str | None = Query(None),
    bucket_width: str = Query("1h"),
    group_by: list[str] = Query(["api_key_id", "model"]),
    page: str | None = Query(None),
    limit: int | None = Query(None),
    x_api_key: str | None = Header(None),
    anthropic_version: str | None = Header(None),
    sim: SimulatorState = Depends(simulator_state),
) -> dict[str, Any]:
    _auth(x_api_key, anthropic_version)
    apply_collector_outage(sim, "anthropic")
    check_width(bucket_width, USAGE_PAGE_LIMITS)

    start = _parse_ts(starting_at)
    end = _parse_ts(ending_at) if ending_at else start + timedelta(hours=1)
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
                "starting_at": cursor.isoformat().replace("+00:00", "Z"),
                "ending_at": bucket_end.isoformat().replace("+00:00", "Z"),
                "results": results,
            }
        )
        cursor = bucket_end

    return paginate(buckets, size, page)


@anthropic_router.get("/v1/organizations/cost_report")
def cost_report(
    starting_at: str = Query(...),
    ending_at: str | None = Query(None),
    bucket_width: str = Query("1d"),
    group_by: list[str] = Query(["description"]),
    page: str | None = Query(None),
    limit: int | None = Query(None),
    x_api_key: str | None = Header(None),
    anthropic_version: str | None = Header(None),
    sim: SimulatorState = Depends(simulator_state),
) -> dict[str, Any]:
    _auth(x_api_key, anthropic_version)
    apply_collector_outage(sim, "anthropic")
    if bucket_width != "1d":
        raise HTTPException(status_code=400, detail="cost_report only supports bucket_width=1d")

    start = _parse_ts(starting_at)
    end = _parse_ts(ending_at) if ending_at else start + timedelta(days=1)
    check_window(bucket_count(start, end, "1d"), "1d", ANTHROPIC_COST_PAGE_LIMITS)
    size = page_size(limit, "1d", ANTHROPIC_COST_PAGE_LIMITS)

    buckets = []
    cursor = start
    while cursor < end:
        bucket_end = cursor + timedelta(days=1)
        results = [
            {
                # A decimal string in cents, as the real report sends it.
                "amount": f"{charge.usd * 100:f}",
                "currency": "USD",
                "cost_type": "tokens",
                "description": f"{charge.model} Usage - {charge.token_type}",
                "model": charge.model,
                "inference_geo": "global",
                "service_tier": "standard",
                "context_window": "0-200k",
                "token_type": charge.token_type,
                "workspace_id": charge.scope,
            }
            for charge in day_charges(
                sim, cursor, _usage, "workspace_id", unknown_model_as="claude-opus-5-5"
            )
        ]
        buckets.append(
            {
                "starting_at": cursor.isoformat().replace("+00:00", "Z"),
                "ending_at": bucket_end.isoformat().replace("+00:00", "Z"),
                "results": results,
            }
        )
        cursor = bucket_end

    return paginate(buckets, size, page)


@anthropic_router.get("/v1/organizations/api_keys")
def list_api_keys(
    after_id: str | None = Query(None),
    before_id: str | None = Query(None),
    status: str | None = Query(None),
    limit: int = Query(50, le=100),
    x_api_key: str | None = Header(None),
    anthropic_version: str | None = Header(None),
) -> dict[str, Any]:
    _auth(x_api_key, anthropic_version)
    keys = [
        {
            "id": f"apikey_{i:02d}",
            "type": "api_key",
            "name": f"Key {i}",
            "partial_key_hint": f"***...{i:04d}",
            "status": "active",
            "created_at": "2026-09-01T00:00:00Z",
            "created_by": {"id": "user_01", "type": "user"},
            "scope": {"type": "workspace", "workspace_id": _WORKSPACES[i % 3]},
            "workspace_id": _WORKSPACES[i % 3],
        }
        for i in range(1, 9)
    ]
    if status:
        keys = [k for k in keys if k["status"] == status]
    return {
        "data": keys,
        "first_id": keys[0]["id"] if keys else None,
        "last_id": keys[-1]["id"] if keys else None,
        "has_more": False,
    }


@anthropic_router.get("/v1/organizations/workspaces")
def list_workspaces(
    include_default: bool = Query(False),
    include_archived: bool = Query(False),
    limit: int = Query(20, le=1000),
    x_api_key: str | None = Header(None),
    anthropic_version: str | None = Header(None),
) -> dict[str, Any]:
    _auth(x_api_key, anthropic_version)
    workspaces = [
        {
            "id": ws_id,
            "name": f"Workspace {i + 1}",
            "type": "workspace",
            "archived_at": None,
            "created_at": "2026-08-01T00:00:00Z",
            "is_default": False,
        }
        for i, ws_id in enumerate(_WORKSPACES)
    ]
    if include_default:
        workspaces.insert(
            0,
            {
                "id": "wrkspc_default",
                "name": "Default Workspace",
                "type": "workspace",
                "archived_at": None,
                "created_at": "2026-01-01T00:00:00Z",
                "is_default": True,
            },
        )
    return {
        "data": workspaces,
        "first_id": workspaces[0]["id"] if workspaces else None,
        "last_id": workspaces[-1]["id"] if workspaces else None,
        "has_more": False,
    }
