"""Usage effects: how an active scenario changes one hour of usage (#38, ADR-0010).

An effect applies to a usage bucket whose start falls inside its scenario's
window, whatever time the request arrives. The baseline for the hour is drawn
first, then each active effect changes it:

- usage_spike: the key reports usage every hour, with its tokens and request
  count multiplied.
- new_model: the key reports usage every hour, on the new model.
- usage_drift: every row's tokens are multiplied by a factor that rises
  linearly from 1 at the window's start to `multiplier` at its end.
- dormant_key_wake: the key, which the baseline never uses, reports usage
  every hour.
- cache_hit_collapse: every row's cached input tokens move to uncached input.

Outage effects act on requests instead; see monitor.simulator.outages.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from monitor.simulator.scenarios import (
    CacheHitCollapse,
    DormantKeyWake,
    NewModel,
    Provider,
    UsageDrift,
    UsageSpike,
)
from monitor.simulator.state import SimulatorState

Row = dict[str, Any]
KeyRow = Callable[[SimulatorState, datetime, str], Row]

# Each provider's (uncached input, cached input) token fields.
_CACHE_FIELDS: dict[Provider, tuple[str, str]] = {
    "anthropic": ("uncached_input_tokens", "cache_read_input_tokens"),
    "openai": ("input_uncached_tokens", "input_cached_tokens"),
}


def _scale(row: Row, factor: float) -> Row:
    """Multiply every token count and request count, nested ones included."""
    scaled: Row = {}
    for name, value in row.items():
        if isinstance(value, dict):
            scaled[name] = _scale(value, factor)
        elif isinstance(value, int) and (name.endswith("_tokens") or name == "num_model_requests"):
            scaled[name] = round(value * factor)
        else:
            scaled[name] = value
    return scaled


def _ensure_key(rows: list[Row], key: str, fresh: Row) -> list[Row]:
    """The rows, with `fresh` added if the key reported no usage this hour."""
    if any(r["api_key_id"] == key for r in rows):
        return rows
    return [*rows, fresh]


def apply_usage_effects(
    sim: SimulatorState, provider: Provider, hour: datetime, rows: list[Row], key_row: KeyRow
) -> list[Row]:
    """The usage for one bucket once every active scenario has changed it."""
    for scenario in sim.scenarios:
        effect = scenario.effect
        if effect.provider != provider or not scenario.active_at(hour):
            continue
        if isinstance(effect, UsageSpike):
            rows = _ensure_key(rows, effect.key, key_row(sim, hour, effect.key))
            rows = [
                _scale(r, effect.multiplier) if r["api_key_id"] == effect.key else r for r in rows
            ]
        elif isinstance(effect, NewModel):
            rows = _ensure_key(rows, effect.key, key_row(sim, hour, effect.key))
            rows = [
                {**r, "model": effect.model} if r["api_key_id"] == effect.key else r for r in rows
            ]
        elif isinstance(effect, DormantKeyWake):
            rows = [*rows, key_row(sim, hour, effect.key)]
        elif isinstance(effect, UsageDrift):
            progress = (hour - scenario.start) / scenario.duration
            factor = 1 + (effect.multiplier - 1) * progress
            rows = [_scale(r, factor) for r in rows]
        elif isinstance(effect, CacheHitCollapse):
            uncached, cached = _CACHE_FIELDS[provider]
            rows = [{**r, uncached: r[uncached] + r[cached], cached: 0} for r in rows]
    return rows
