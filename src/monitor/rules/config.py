"""Rule definitions loaded from YAML (issue #39, ADR-0003).

`rules.yaml` lists the rules the `rules` command evaluates. Each entry names
a rule type from the registry, its parameters, its lifecycle policy and its
runbook. Counts are evaluations; `cooldown` and `reminder_interval` are
durations written as a number and a unit: `30m`, `4h`, `7d`.

A malformed file raises `RuleConfigError` naming the rule and the field, so
a typo stops the cycle instead of silently dropping a rule.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from monitor.rules.lifecycle import Policy

_DURATION = re.compile(r"^(\d+)([mhd])$")
_UNITS = {"m": "minutes", "h": "hours", "d": "days"}


class RuleConfigError(ValueError):
    """The rules file cannot be used as written."""


def parse_duration(value: str) -> timedelta:
    """Parse `30m`, `4h` or `7d` into a timedelta."""
    match = _DURATION.match(str(value).strip())
    if match is None:
        raise ValueError(f"{value!r} is not a duration like 30m, 4h or 7d")
    amount, unit = match.groups()
    return timedelta(**{_UNITS[unit]: int(amount)})


@dataclass(frozen=True)
class RuleSpec:
    """One rule from the rules file."""

    id: str
    type: str
    severity: str
    summary: str
    runbook: str
    policy: Policy
    params: dict[str, Any] = field(default_factory=dict)


class _RuleModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    type: str
    severity: str = Field(pattern="^(info|warning|critical)$")
    summary: str
    runbook: str
    params: dict[str, Any] = Field(default_factory=dict)
    for_evaluations: int = Field(ge=1)
    resolve_after: int = Field(ge=1)
    cooldown: timedelta
    reminder_interval: timedelta | None = None

    @field_validator("cooldown", "reminder_interval", mode="before")
    @classmethod
    def _duration(cls, value: Any) -> Any:
        return None if value is None else parse_duration(value)


def load_rules(path: Path, known_types: Collection[str]) -> list[RuleSpec]:
    """Load and validate every rule in the file at `path`."""
    try:
        document = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        raise RuleConfigError(f"cannot read rules file {path}: {exc}") from exc

    entries = document.get("rules") if isinstance(document, dict) else None
    if not isinstance(entries, list):
        raise RuleConfigError(f"{path}: expected a top-level 'rules' list")

    specs: list[RuleSpec] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        name = entry.get("id", f"rule #{index + 1}") if isinstance(entry, dict) else index
        try:
            model = _RuleModel.model_validate(entry)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
            )
            raise RuleConfigError(f"{path}: rule {name}: {problems}") from exc
        if model.type not in known_types:
            raise RuleConfigError(f"{path}: rule {model.id}: unknown type {model.type!r}")
        if model.id in seen:
            raise RuleConfigError(f"{path}: duplicate rule id {model.id!r}")
        seen.add(model.id)
        specs.append(
            RuleSpec(
                id=model.id,
                type=model.type,
                severity=model.severity,
                summary=model.summary,
                runbook=model.runbook,
                params=model.params,
                policy=Policy(
                    for_evaluations=model.for_evaluations,
                    resolve_after=model.resolve_after,
                    cooldown=model.cooldown,
                    reminder_interval=model.reminder_interval,
                ),
            )
        )
    return specs
