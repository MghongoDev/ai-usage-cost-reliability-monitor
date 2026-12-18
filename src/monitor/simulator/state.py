"""What one simulator app serves from: its seed, scenarios, clock and sleep (#38, ADR-0010).

`create_app` stores one `SimulatorState` on the app. Endpoints read it from
the request, so two apps with different seeds or scenarios can run side by
side, and a test can pass a fixed clock and a sleep that does not wait.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TypeVar

from fastapi import Request

from monitor.simulator.scenarios import Provider, Scenario, active_scenarios

E = TypeVar("E")


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class SimulatorState:
    seed: int
    scenarios: list[Scenario] = field(default_factory=list)
    clock: Callable[[], datetime] = utc_now
    sleep: Callable[[float], None] = lambda _seconds: None

    def rng(self, hour: datetime, tag: str) -> random.Random:
        """A generator fixed by the seed, the hour and what is being drawn."""
        return random.Random(f"{self.seed}:{hour:%Y%m%d%H}:{tag}")

    def active(self, provider: Provider, effect_type: type[E], at: datetime) -> list[E]:
        """The effects of one type, for one provider, whose window contains `at`."""
        found: list[E] = []
        for scenario in active_scenarios(self.scenarios, at):
            effect = scenario.effect
            if effect.provider == provider and isinstance(effect, effect_type):
                found.append(effect)
        return found


def simulator_state(request: Request) -> SimulatorState:
    state: SimulatorState = request.app.state.simulator
    return state
