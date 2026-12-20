"""Monthly budgets loaded from budgets.yaml (#44, ADR-0013).

Each entry gives one scope a monthly amount from a given month on. The amount
applies to every later month until another entry for the scope replaces it.

A malformed file raises `BudgetConfigError` naming the entry and the field, so
a typo stops the load instead of leaving a scope without its budget.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class BudgetConfigError(ValueError):
    """The budgets file cannot be used as written."""


@dataclass(frozen=True)
class Budget:
    """What one scope may spend a month, from the first day of *month* on."""

    scope_id: str
    month: date
    amount_usd: Decimal


class _BudgetModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope_id: str = Field(min_length=1)
    start: str = Field(alias="from", pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    amount_usd: Decimal = Field(gt=0, decimal_places=2)


def load_budgets(path: Path) -> list[Budget]:
    """Load and validate every budget in the file at `path`."""
    try:
        document = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        raise BudgetConfigError(f"cannot read budgets file {path}: {exc}") from exc

    entries = document.get("budgets") if isinstance(document, dict) else None
    if not isinstance(entries, list):
        raise BudgetConfigError(f"{path}: expected a top-level 'budgets' list")

    budgets: list[Budget] = []
    seen: set[tuple[str, date]] = set()
    for number, entry in enumerate(entries, start=1):
        try:
            model = _BudgetModel.model_validate(entry)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
            )
            raise BudgetConfigError(f"{path}: budget #{number}: {problems}") from exc
        budget = Budget(model.scope_id, date.fromisoformat(f"{model.start}-01"), model.amount_usd)
        if (budget.scope_id, budget.month) in seen:
            raise BudgetConfigError(
                f"{path}: budget #{number}: {model.scope_id} is listed twice from {model.start}"
            )
        seen.add((budget.scope_id, budget.month))
        budgets.append(budget)
    return budgets
