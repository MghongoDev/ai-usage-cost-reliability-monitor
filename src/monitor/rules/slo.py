"""The SLO burn rule (#45, ADR-0003, ADR-0014).

Burn rate is a provider's error rate divided by its error budget, which is 1%.
The rule returns a finding when the fast or the slow window burns above its
limit. A window must also hold `min_failures` failed probes, because with four
probes an hour a single failure is already a burn rate of 25.

provider_health does the counting. Hours with no usable probe result are
unknown: they neither raise nor lower the burn rate.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

from monitor.rules.config import parse_duration
from monitor.rules.engine import Finding

DEFAULTS = {
    "fast_window": "1h",
    "fast_burn": 14.4,
    "slow_window": "24h",
    "slow_burn": 3.0,
    "min_failures": 2,
}

BURNING = """
SELECT provider, up, down, burn_rate
FROM provider_health(:now, :lookback)
WHERE burn_rate > :limit AND down >= :min_failures
"""


def slo_burn_rule(conn: Connection, params: dict[str, Any], now: datetime) -> list[Finding]:
    """One finding per provider that burns its error budget too fast in either window."""
    settings = {**DEFAULTS, **params}
    for name in ("fast_burn", "slow_burn", "min_failures"):
        if settings[name] <= 0:
            raise ValueError(f"the slo_burn rule needs {name} above 0")

    burning: dict[str, list[tuple[str, Any]]] = {}
    for speed in ("fast", "slow"):
        window = str(settings[f"{speed}_window"])
        rows = conn.execute(
            text(BURNING),
            {
                "now": now,
                "lookback": parse_duration(window),
                "limit": settings[f"{speed}_burn"],
                "min_failures": settings["min_failures"],
            },
        )
        for row in rows:
            burning.setdefault(row.provider, []).append((window, row))

    findings = []
    for provider, windows in sorted(burning.items()):
        described = " and ".join(
            f"{row.burn_rate:.1f} times the allowed rate over the last {window}"
            f" ({row.down} of {row.up + row.down} probes failed)"
            for window, row in windows
        )
        findings.append(
            Finding(
                subject=provider,
                detail=f"{provider} is failing probes at {described}",
                provider=provider,
                amount=", ".join(f"{row.burn_rate:.1f}x over {window}" for window, row in windows),
            )
        )
    return findings
