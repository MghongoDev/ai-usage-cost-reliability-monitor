"""The simulator: a FastAPI app that mimics both providers' admin and message endpoints.

It exists so the whole system runs from a fresh clone with no vendor keys. It
behaves like the real APIs on the awkward parts the collector has to handle:
auth headers, per-bucket-width window limits, page-token pagination, empty
buckets for idle intervals, and null dimensions for console/default-scope usage.
Each provider also has a message endpoint for probes (#37).

The app serves the data its seed draws and injects the scenarios it is given
(#38, ADR-0010).
"""

import time
from collections.abc import Callable
from datetime import datetime

from fastapi import FastAPI

from monitor.config import settings
from monitor.simulator.anthropic import anthropic_router
from monitor.simulator.messages import anthropic_messages_router, openai_messages_router
from monitor.simulator.openai import openai_router
from monitor.simulator.scenarios import Scenario, load_scenarios
from monitor.simulator.state import SimulatorState, utc_now

__all__ = ["create_app"]


def create_app(
    seed: int | None = None,
    scenarios: list[Scenario] | None = None,
    clock: Callable[[], datetime] = utc_now,
    sleep: Callable[[float], None] = time.sleep,
) -> FastAPI:
    """Build a simulator app.

    The seed and scenarios default to SEED and SCENARIOS_FILE from config;
    pass `scenarios=[]` for the clean baseline. `clock` decides which outage
    scenarios are active for a request, and `sleep` is how a request waits
    out an injected delay (#38, ADR-0010).
    """
    app = FastAPI(title="AI Usage Monitor Simulator")
    app.state.simulator = SimulatorState(
        seed=settings.seed if seed is None else seed,
        scenarios=load_scenarios(settings.scenarios_file) if scenarios is None else scenarios,
        clock=clock,
        sleep=sleep,
    )
    app.include_router(anthropic_router, prefix="/anthropic")
    app.include_router(openai_router, prefix="/openai")
    app.include_router(anthropic_messages_router, prefix="/anthropic")
    app.include_router(openai_messages_router, prefix="/openai")

    @app.get("/health")
    def health() -> dict[str, str]:
        """Say the simulator answers requests. Compose waits for this (#47)."""
        return {"status": "ok", "service": "simulator"}

    return app


# Module-level ASGI app instance used by the container entrypoint
# (uvicorn monitor.simulator.app:app) and any ASGI server.
app = create_app()
