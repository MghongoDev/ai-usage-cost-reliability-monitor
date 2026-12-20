"""Reconciliation: estimated vs billed cost per scope per day.

The core acceptance criterion: reconciliation compares estimated against
billed cost per scope per day with a recon_error_pct metric. Residuals are
expected from batch discounts, priority-tier gaps, code execution, and
rounding — they're investigated, not hidden.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, text

from monitor.config import settings
from monitor.db.upsert import budget_projection_query

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


@pytest.fixture()
def db():
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE usage_fact, cost_fact, key_inventory,"
                " price_table, budget, collector_run, raw_payload"
            )
        )
    yield engine
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE usage_fact, cost_fact, key_inventory,"
                " price_table, budget, collector_run, raw_payload"
            )
        )
    engine.dispose()


class TestBudgetProjection:
    def test_mtd_and_projected_spend(self, db) -> None:
        from monitor.db.upsert import upsert_budget_rows, upsert_cost_rows

        with db.begin() as conn:
            upsert_budget_rows(
                conn,
                [{"scope_id": "wrkspc_01", "month": "2026-10-01", "amount_usd": 100.00}],
            )
            upsert_cost_rows(
                conn,
                [
                    {
                        "provider": "anthropic",
                        "day": "2026-10-14",
                        "scope_id": "wrkspc_01",
                        "line_item": "Usage",
                        "amount_usd": 10.00,
                        "description": "Usage",
                        "cost_type": "tokens",
                    },
                    {
                        "provider": "anthropic",
                        "day": "2026-10-14",
                        "scope_id": "wrkspc_02",
                        "line_item": "Usage",
                        "amount_usd": 5.00,
                        "description": "Usage",
                        "cost_type": "tokens",
                    },
                ],
                now=NOW,
            )
            rows = budget_projection_query(
                conn, month="2026-10-01", now=datetime(2026, 10, 14, 12, 0, tzinfo=UTC)
            )

        wrkspc_01 = [r for r in rows if r.scope_id == "wrkspc_01"]
        assert len(wrkspc_01) == 1
        row = wrkspc_01[0]
        assert row.mtd_usd == pytest.approx(10.00, rel=1e-3)
        assert row.budget_usd == pytest.approx(100.00, rel=1e-3)
        # 14 days into a 31-day month, $10 spent: 10 / 14 * 31
        assert float(row.projected_usd) == pytest.approx(22.14, abs=0.01)

    def test_percent_of_budget(self, db) -> None:
        from monitor.db.upsert import upsert_budget_rows, upsert_cost_rows

        with db.begin() as conn:
            upsert_budget_rows(
                conn,
                [{"scope_id": "wrkspc_01", "month": "2026-10-01", "amount_usd": 100.00}],
            )
            upsert_cost_rows(
                conn,
                [
                    {
                        "provider": "anthropic",
                        "day": "2026-10-14",
                        "scope_id": "wrkspc_01",
                        "line_item": "Usage",
                        "amount_usd": 50.00,
                        "description": "Usage",
                        "cost_type": "tokens",
                    }
                ],
                now=NOW,
            )
            rows = budget_projection_query(
                conn, month="2026-10-01", now=datetime(2026, 10, 14, 12, 0, tzinfo=UTC)
            )

        row = [r for r in rows if r.scope_id == "wrkspc_01"][0]
        assert row.pct_of_budget == pytest.approx(50.0, rel=1e-2)
