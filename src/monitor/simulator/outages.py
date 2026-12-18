"""Outage effects: how an active scenario changes a request (#38, ADR-0010).

An outage applies to a request that arrives inside its scenario's window, by
the simulator's clock, whatever time range the request asks about.

- probe_outage: each request to the provider's message endpoint either waits
  `delay_seconds`, past the probe timeout, or gets a 500. The share that
  waits is `timeout_share`; the choice is drawn from the seed and the
  request's arrival time.
- collector_outage: the provider's usage and cost endpoints answer 503.

Usage effects act on buckets instead; see monitor.simulator.effects.
"""

from __future__ import annotations

import random

from fastapi import HTTPException

from monitor.simulator.scenarios import ProbeOutage, Provider
from monitor.simulator.state import SimulatorState


def apply_probe_outage(sim: SimulatorState, provider: Provider) -> None:
    """Fail or delay a message request if a probe outage is active."""
    now = sim.clock()
    for scenario in sim.active(provider, "probe_outage", now):
        effect = scenario.effect
        assert isinstance(effect, ProbeOutage)
        if random.Random(f"{sim.seed}:{now.isoformat()}:outage").random() < effect.timeout_share:
            sim.sleep(effect.delay_seconds)
            return
        raise HTTPException(status_code=500, detail="simulated provider outage")


def apply_collector_outage(sim: SimulatorState, provider: Provider) -> None:
    """Refuse a usage or cost request if a collector outage is active."""
    if sim.active(provider, "collector_outage", sim.clock()):
        raise HTTPException(status_code=503, detail="simulated collector outage")
