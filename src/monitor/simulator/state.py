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

from fastapi import Request

from monitor.simulator.scenarios import Provider, Scenario, active_scenarios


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

    def active(self, provider: Provider, effect_type: str, at: datetime) -> list[Scenario]:
        """Scenarios of one effect type, for one provider, active at `at`."""
        return [
            s
            for s in active_scenarios(self.scenarios, at)
            if s.effect.provider == provider and s.effect.type == effect_type
        ]


def simulator_state(request: Request) -> SimulatorState:
    state: SimulatorState = request.app.state.simulator
    return state
