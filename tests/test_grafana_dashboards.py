"""The overview dashboard's panels show the collected data (#43, ADR-0012).

Each test runs a panel's own SQL as Grafana's read-only role, after the real
`collect` command has run against the simulator. Grafana expands its macros
before it sends a query, so `expand` does the same here.
"""

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.collectors.anthropic import AnthropicUsageSource
from monitor.collectors.openai import OpenAIUsageSource
from monitor.config import Settings, settings
from monitor.simulator.app import create_app

GRAFANA = Path(__file__).parent.parent / "grafana"
READER = "grafana_reader"
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
RANGE = (NOW - timedelta(days=7), NOW)
TABLES = "usage_fact, cost_fact, key_inventory, collector_run, raw_payload"

UNPRICED = "Models without a price"
ALL_CLASSES = ("input_uncached", "input_cached", "cache_creation", "output")
PANELS_WITH_DATA = (
    "Billed spend by provider",
    "Billed spend by scope",
    "Tokens by provider",
    "Tokens by scope",
    "Tokens by key",
)


def overview() -> dict[str, Any]:
    return json.loads((GRAFANA / "dashboards" / "overview.json").read_text())


def panel(title: str) -> dict[str, Any]:
    return next(p for p in overview()["panels"] if p["title"] == title)


def expand(sql: str) -> str:
    """Replace the Grafana macros the panels use, the way the Postgres plugin does."""
    start, end = (moment.strftime("%Y-%m-%dT%H:%M:%SZ") for moment in RANGE)
    sql = re.sub(r"\$__timeFilter\(([^)]*)\)", rf"\1 BETWEEN '{start}' AND '{end}'", sql)
    sql = re.sub(
        r"\$__timeGroupAlias\((\w+),\s*\$__interval\)",
        r'floor(extract(epoch from \1)/3600)*3600 AS "time"',
        sql,
    )
    assert "$" not in sql, f"a macro this test does not expand: {sql}"
    return sql


@pytest.fixture()
def db():
    engine = create_engine(settings.database_url)
    yield engine
    engine.dispose()


@pytest.fixture()
def collected(db, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two collect cycles a day apart, so the key inventory has two snapshots."""
    simulator = TestClient(create_app())

    def answer(request: httpx.Request) -> httpx.Response:
        response = simulator.request(
            request.method,
            request.url.path,
            params=dict(request.url.params),
            headers=dict(request.headers),
        )
        return httpx.Response(response.status_code, json=response.json(), request=request)

    transport = httpx.MockTransport(answer)
    monkeypatch.setattr(
        cli.anthropic,
        "AnthropicUsageSource",
        lambda **_: AnthropicUsageSource(
            base_url="http://sim/anthropic", admin_key="test-key", transport=transport
        ),
    )
    monkeypatch.setattr(
        cli.openai,
        "OpenAIUsageSource",
        lambda **_: OpenAIUsageSource(
            base_url="http://sim/openai", admin_key="test-key", transport=transport
        ),
    )
    with db.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES}"))
    runner = CliRunner()
    assert runner.invoke(cli.app, ["seed-prices"]).exit_code == 0
    for moment in (NOW - timedelta(days=1), NOW):
        monkeypatch.setattr(cli, "_utcnow", lambda moment=moment: moment)
        result = runner.invoke(cli.app, ["collect"])
        assert result.exit_code == 0, result.output


def rows(db, title: str) -> list[dict[str, Any]]:
    """What the panel's query returns to Grafana's role."""
    (target,) = panel(title)["targets"]
    with db.connect() as conn:
        conn.execute(text(f"SET ROLE {READER}"))
        result = conn.exec_driver_sql(expand(target["rawSql"]))
        return [dict(row) for row in result.mappings()]


def test_the_dashboard_has_exactly_the_panels_tested_here() -> None:
    assert sorted(p["title"] for p in overview()["panels"]) == sorted((*PANELS_WITH_DATA, UNPRICED))


@pytest.mark.parametrize("title", PANELS_WITH_DATA)
def test_a_panel_returns_rows_for_both_providers(db, collected, title: str) -> None:
    found = rows(db, title)

    text_values = " ".join(str(value) for row in found for value in row.values())
    assert "anthropic" in text_values
    assert "openai" in text_values


def test_each_spend_breakdown_adds_up_to_the_bills(db, collected) -> None:
    with db.connect() as conn:
        billed = conn.execute(text("SELECT sum(amount_usd) FROM cost_fact")).scalar_one()

    assert billed > 0
    for title in ("Billed spend by provider", "Billed spend by scope"):
        assert sum(row["usd"] for row in rows(db, title)) == billed, title


def test_each_token_breakdown_adds_up_to_the_usage(db, collected) -> None:
    with db.connect() as conn:
        used = conn.execute(
            text(
                "SELECT sum(input_uncached + input_cached + cache_creation + output_tokens)"
                " FROM usage_fact"
            )
        ).scalar_one()

    assert used > 0
    for title in ("Tokens by provider", "Tokens by scope", "Tokens by key"):
        assert sum(row["tokens"] for row in rows(db, title)) == used, title


def add_usage(db, *, at: datetime = NOW - timedelta(hours=2), model: str | None) -> None:
    """One usage row of 75 tokens with no scope and no key."""
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO usage_fact (provider, bucket_start, bucket_width, model,"
                " input_uncached, output_tokens) VALUES ('openai', :at, '1h', :model, 70, 5)"
            ),
            {"at": at, "model": model},
        )


def add_bill(db, day: str) -> None:
    """A bill of 1000 USD with no scope."""
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO cost_fact (provider, day, line_item, amount_usd)"
                " VALUES ('openai', :day, 'usage', 1000)"
            ),
            {"day": day},
        )


@pytest.mark.parametrize("title", ("Tokens by provider", "Tokens by scope", "Tokens by key"))
def test_a_token_panel_leaves_out_usage_before_the_range(db, collected, title: str) -> None:
    before = rows(db, title)
    add_usage(db, at=RANGE[0] - timedelta(hours=1), model="gpt-4o")

    assert rows(db, title) == before


@pytest.mark.parametrize("title", ("Billed spend by provider", "Billed spend by scope"))
def test_a_spend_panel_counts_only_days_that_start_in_the_range(db, collected, title: str) -> None:
    """The range starts at noon on 13 December, so that day's bar is off the chart."""
    before = rows(db, title)
    add_bill(db, "2026-12-13")
    assert rows(db, title) == before

    add_bill(db, "2026-12-14")
    assert sum(row["usd"] for row in rows(db, title)) == sum(row["usd"] for row in before) + 1000


def test_rows_without_a_scope_or_key_are_labelled(db, collected) -> None:
    with db.begin() as conn:
        conn.execute(text("TRUNCATE usage_fact, cost_fact"))
    add_usage(db, model="gpt-4o")
    add_bill(db, "2026-12-20")

    assert [row["scope"] for row in rows(db, "Billed spend by scope")] == ["openai / (no scope)"]
    assert [row["scope"] for row in rows(db, "Tokens by scope")] == ["openai / (no scope)"]
    assert [row["key"] for row in rows(db, "Tokens by key")] == ["(no key)"]


def test_the_unpriced_panel_is_empty_when_every_model_has_a_price(db, collected) -> None:
    assert rows(db, UNPRICED) == []


def test_the_unpriced_panel_shows_a_model_missing_from_the_price_table(db, collected) -> None:
    add_usage(db, model="model-nobody-priced")

    (row,) = rows(db, UNPRICED)

    assert (row["provider"], row["model"], row["tokens"]) == ("openai", "model-nobody-priced", 75)


def test_the_unpriced_panel_shows_usage_without_a_model(db, collected) -> None:
    add_usage(db, model=None)

    assert [row["model"] for row in rows(db, UNPRICED)] == ["(no model)"]


def test_the_unpriced_panel_leaves_out_usage_before_the_range(db, collected) -> None:
    add_usage(db, at=RANGE[0] - timedelta(hours=1), model="model-nobody-priced")

    assert rows(db, UNPRICED) == []


@pytest.mark.parametrize(
    ("classes", "starts", "ends"),
    [
        (ALL_CLASSES[1:], "2026-01-01", None),
        (
            ("input_uncached", "input_cached", "cache_creation", "output"),
            "2026-01-01",
            "2026-02-01",
        ),
        (ALL_CLASSES, "2999-01-01", None),
    ],
    ids=["one kind of token has no price", "the price has ended", "the price has not started"],
)
def test_the_unpriced_panel_shows_a_model_without_a_full_current_price(
    db, collected, classes: tuple[str, ...], starts: str, ends: str | None
) -> None:
    add_usage(db, model="model-half-priced")
    with db.begin() as conn:
        for token_class in classes:
            conn.execute(
                text(
                    "INSERT INTO price_table (provider, model, token_class, usd_per_million,"
                    " effective_from, effective_to)"
                    " VALUES ('openai', 'model-half-priced', :token_class, 1, :starts, :ends)"
                ),
                {"token_class": token_class, "starts": starts, "ends": ends},
            )
    try:
        assert [row["model"] for row in rows(db, UNPRICED)] == ["model-half-priced"]
    finally:
        with db.begin() as conn:
            conn.execute(text("DELETE FROM price_table WHERE model = 'model-half-priced'"))


def test_an_alert_link_opens_the_overview_dashboard() -> None:
    default_url = Settings.model_fields["dashboard_url"].default
    assert default_url.rsplit("/d/", 1)[1] == overview()["uid"]


def test_every_panel_reads_the_database_as_the_read_only_role() -> None:
    config = yaml.safe_load((GRAFANA / "provisioning/datasources/postgres.yml").read_text())
    (source,) = config["datasources"]

    assert source["user"] == READER
    for each in overview()["panels"]:
        assert each["datasource"]["uid"] == source["uid"]
        assert all(target["datasource"]["uid"] == source["uid"] for target in each["targets"])
