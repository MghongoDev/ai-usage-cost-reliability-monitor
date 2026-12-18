"""Scenarios: labelled incidents the simulator injects (#38, ADR-0010).

`scenarios.yaml` lists them. Each has a name, a start, a duration, its ground
truth and one effect. Its window runs from the start until start plus
duration; nothing inside the effect repeats those times.

A malformed file raises `ScenarioFileError` naming the scenario and the
problem, so a typo stops the simulator instead of silently dropping an
incident.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

Provider = Literal["anthropic", "openai"]

_DURATION = re.compile(r"^(\d+)([smhd])$")
_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}


class ScenarioFileError(ValueError):
    """The scenario file cannot be used as written."""


class _Effect(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    provider: Provider


class UsageSpike(_Effect):
    """One key's tokens multiplied: a runaway loop."""

    type: Literal["usage_spike"]
    key: str
    multiplier: float = Field(gt=0)


class NewModel(_Effect):
    """One key's usage moves to a model the provider never served before."""

    type: Literal["new_model"]
    key: str
    model: str


class UsageDrift(_Effect):
    """Every key's tokens rise steadily, reaching `multiplier` at the window's end."""

    type: Literal["usage_drift"]
    multiplier: float = Field(gt=0)


class ProbeOutage(_Effect):
    """The message endpoint fails: a share of requests wait past the probe
    timeout, and the rest get a 5xx."""

    type: Literal["probe_outage"]
    timeout_share: float = Field(ge=0, le=1)
    delay_seconds: float = Field(gt=0)


class CollectorOutage(_Effect):
    """The usage and cost endpoints answer 503."""

    type: Literal["collector_outage"]


class DormantKeyWake(_Effect):
    """A key that has never been used starts reporting usage every hour."""

    type: Literal["dormant_key_wake"]
    key: str


class CacheHitCollapse(_Effect):
    """Cached input tokens become uncached; the input total stays the same."""

    type: Literal["cache_hit_collapse"]


Effect = Annotated[
    UsageSpike
    | NewModel
    | UsageDrift
    | ProbeOutage
    | CollectorOutage
    | DormantKeyWake
    | CacheHitCollapse,
    Field(discriminator="type"),
]


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    start: datetime
    duration: timedelta
    ground_truth: str = Field(min_length=1)
    effect: Effect

    @field_validator("start")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("start needs a time zone, such as Z")
        return value

    @field_validator("duration", mode="before")
    @classmethod
    def _parse_duration(cls, value: object) -> timedelta:
        match = _DURATION.match(str(value))
        if not match or int(match.group(1)) == 0:
            raise ValueError(f"duration {value!r} must look like 30m, 3h or 14d")
        return timedelta(**{_UNITS[match.group(2)]: int(match.group(1))})

    @property
    def end(self) -> datetime:
        return self.start + self.duration

    def active_at(self, at: datetime) -> bool:
        return self.start <= at < self.end


def load_scenarios(path: str | Path) -> list[Scenario]:
    """Read and check every scenario in a scenarios file."""
    raw = yaml.safe_load(Path(path).read_text()) or {}
    entries = raw.get("scenarios") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        raise ScenarioFileError(f"{path}: expected a top-level 'scenarios' list")

    scenarios = []
    for index, entry in enumerate(entries):
        name = entry.get("name", f"#{index + 1}") if isinstance(entry, dict) else f"#{index + 1}"
        try:
            scenarios.append(Scenario.model_validate(entry))
        except ValidationError as err:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}"
                + (f" (got {e['input']!r})" if e["type"] == "union_tag_invalid" else "")
                for e in err.errors()
            )
            raise ScenarioFileError(f"scenario {name}: {problems}") from err

    names = [s.name for s in scenarios]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        raise ScenarioFileError(f"duplicate scenario names: {', '.join(duplicates)}")
    return scenarios


def active_scenarios(scenarios: list[Scenario], at: datetime) -> list[Scenario]:
    """The scenarios whose window contains `at`."""
    return [s for s in scenarios if s.active_at(at)]
