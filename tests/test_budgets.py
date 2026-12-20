"""Monthly budgets load from budgets.yaml into the budget table (#44, ADR-0013).

The table always matches the file, so the load-budgets command also removes
what the file no longer lists.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.budgets import BudgetConfigError, load_budgets
from monitor.config import settings

VALID = """
budgets:
  - scope_id: wrkspc_01
    from: 2026-10
    amount_usd: 100.50
  - scope_id: wrkspc_01
    from: 2026-12
    amount_usd: 200
"""


def write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "budgets.yaml"
    path.write_text(body)
    return path


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cli, "_engine", None)
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE budget"))
    yield engine
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE budget"))
    engine.dispose()


def stored(db) -> list[tuple[str, date, Decimal]]:
    with db.connect() as conn:
        rows = conn.execute(
            text("SELECT scope_id, month, amount_usd FROM budget ORDER BY scope_id, month")
        )
        return [tuple(row) for row in rows]


def load(path: Path) -> None:
    result = CliRunner().invoke(cli.app, ["load-budgets", "--budgets-file", str(path)])
    assert result.exit_code == 0, result.output


def test_load_budgets_stores_each_entry_and_is_safe_to_run_again(db, tmp_path: Path) -> None:
    path = write(tmp_path, VALID)
    load(path)
    load(path)

    assert stored(db) == [
        ("wrkspc_01", date(2026, 10, 1), Decimal("100.50")),
        ("wrkspc_01", date(2026, 12, 1), Decimal("200.00")),
    ]


def test_a_budget_taken_out_of_the_file_leaves_the_table(db, tmp_path: Path) -> None:
    load(write(tmp_path, VALID))
    load(write(tmp_path, VALID.split("  - scope_id: wrkspc_01\n    from: 2026-12")[0]))

    assert [month for _, month, _ in stored(db)] == [date(2026, 10, 1)]


def test_a_bad_file_leaves_the_stored_budgets_alone(db, tmp_path: Path) -> None:
    load(write(tmp_path, VALID))
    bad = write(tmp_path, VALID.replace("100.50", "-1"))
    result = CliRunner().invoke(cli.app, ["load-budgets", "--budgets-file", str(bad)])

    assert result.exit_code != 0
    assert len(stored(db)) == 2


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        ("nothing: here", "budgets"),
        (VALID.replace("2026-12", "2026-13"), "from"),
        (VALID.replace("2026-12", "December"), "from"),
        (VALID.replace("amount_usd: 200", "amount_usd: 0"), "amount_usd"),
        (VALID.replace("amount_usd: 200", "amount_usd: 1.005"), "amount_usd"),
        (VALID.replace("amount_usd: 200", "amount: 200"), "amount"),
        (VALID.replace("2026-12", "2026-10"), "twice"),
    ],
)
def test_a_mistake_in_the_file_is_named(tmp_path: Path, body: str, problem: str) -> None:
    with pytest.raises(BudgetConfigError, match=problem):
        load_budgets(write(tmp_path, body))


def test_the_repository_file_budgets_every_simulated_scope() -> None:
    scopes = {budget.scope_id for budget in load_budgets(Path("budgets.yaml"))}

    assert scopes == {"wrkspc_01", "wrkspc_02", "wrkspc_03", "proj_01", "proj_02", "proj_03"}
