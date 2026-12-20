"""A day's bill, worked out from the usage the simulator serves (#44, ADR-0013).

A provider bills from its own rates, so these are the simulator's and not the
monitor's price_table: if they shared one, a wrong price would change the bill
and the estimate alike, and reconciliation could never show it. Rates come
from docs/api-notes-anthropic.md and docs/api-notes-openai.md. They differ
from price_table in two ways:

- Anthropic's one-hour cache writes cost twice the input price. price_table
  has one cache-write price, the five-minute one.
- A model with no rate here, such as one a `new_model` scenario invents, is
  billed at another model's rate. The monitor has no price for it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from monitor.simulator.state import SimulatorState

MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class Charge:
    """One bill line: what a scope owes for one kind of token on one model."""

    scope: str | None
    model: str
    token_type: str
    tokens: int
    usd: Decimal


def _anthropic(base: str, cached: str, output: str) -> dict[str, Decimal]:
    return {
        "uncached_input_tokens": Decimal(base),
        "cache_read_input_tokens": Decimal(cached),
        "cache_creation.ephemeral_5m_input_tokens": Decimal(base) * Decimal("1.25"),
        "cache_creation.ephemeral_1h_input_tokens": Decimal(base) * 2,
        "output_tokens": Decimal(output),
    }


def _openai(base: str, cached: str, output: str) -> dict[str, Decimal]:
    return {
        "input_uncached_tokens": Decimal(base),
        "input_cached_tokens": Decimal(cached),
        "input_cache_write_tokens": Decimal(base),
        "output_tokens": Decimal(output),
    }


# USD per million tokens, by model and by the usage report's token field.
RATES: dict[str, dict[str, Decimal]] = {
    "claude-opus-5-5": _anthropic("4.00", "0.20", "20.00"),
    "claude-sonnet-5": _anthropic("2.00", "0.20", "10.00"),
    "claude-haiku-5-5": _anthropic("0.10", "0.01", "0.50"),
    "gpt-4o": _openai("2.50", "1.25", "10.00"),
    "gpt-4o-mini": _openai("0.15", "0.075", "0.60"),
    "o3-mini": _openai("1.10", "0.55", "4.40"),
}


def _token_count(row: dict[str, Any], field: str) -> int:
    value: Any = row
    for part in field.split("."):
        value = value[part]
    return int(value)


def _hours_so_far(day: datetime, now: datetime) -> Iterator[datetime]:
    for hour in range(24):
        start = day + timedelta(hours=hour)
        if start < now:
            yield start


def day_charges(
    sim: SimulatorState,
    day: datetime,
    usage: Callable[[SimulatorState, datetime], list[dict[str, Any]]],
    scope_field: str,
    unknown_model_as: str,
) -> list[Charge]:
    """The charges for the hours of *day* that have started by the simulator's clock.

    A model with no rate is billed at the rates of *unknown_model_as*.
    """

    def rates(model: str) -> dict[str, Decimal]:
        return RATES.get(model, RATES[unknown_model_as])

    tokens: dict[tuple[str | None, str, str], int] = defaultdict(int)
    for hour in _hours_so_far(day, sim.clock()):
        for row in usage(sim, hour):
            for field in rates(row["model"]):
                tokens[row[scope_field], row["model"], field] += _token_count(row, field)
    return [
        Charge(scope, model, field, count, count * rates(model)[field] / MILLION)
        for (scope, model, field), count in sorted(
            tokens.items(), key=lambda item: (item[0][0] or "", *item[0][1:])
        )
        if count
    ]
