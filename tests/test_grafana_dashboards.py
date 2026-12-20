"""The dashboards' panels show the stored data (#43, #44, #45, ADR-0012 to ADR-0014).

Each test runs a panel's own SQL as Grafana's read-only role, after the real
`collect` command has run against the simulator. Grafana expands its macros
before it sends a query, so `expand` does the same here.
"""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor.config import Settings, settings

GRAFANA = Path(__file__).parent.parent / "grafana"
READER = "grafana_reader"
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
RANGE = (NOW - timedelta(days=7), NOW)
TABLES = "usage_fact, cost_fact, key_inventory, collector_run, raw_payload"

UNPRICED = "Models without a price"
ALL_CLASSES = ("input_uncached", "input_cached", "cache_creation", "output")
OVERVIEW_PANELS = (
    "Billed spend by provider",
    "Billed spend by scope",
    "Tokens by provider",
    "Tokens by scope",
    "Tokens by key",
)
COST_PANELS = (
    "Estimated cost by scope",
    "Estimated cost by key",
    "Reconciliation error by provider",
    "Reconciliation by scope and day",
)
RELIABILITY_PANELS = (
    "Availability",
    "Latency",
    "Fast burn rate (1 hour)",
    "Slow burn rate (24 hours)",
    "Error mix",
)
DASHBOARDS = ("overview", "cost", "reliability")


def dashboard(name: str) -> dict[str, Any]:
    return json.loads((GRAFANA / "dashboards" / f"{name}.json").read_text())


def all_panels() -> list[dict[str, Any]]:
    return [panel for name in DASHBOARDS for panel in dashboard(name)["panels"]]


def panel(title: str) -> dict[str, Any]:
    return next(p for p in all_panels() if p["title"] == title)


def expand(sql: str) -> str:
    """Replace the Grafana macros the panels use, the way the Postgres plugin does."""
    start, end = (moment.strftime("%Y-%m-%dT%H:%M:%SZ") for moment in RANGE)
    sql = re.sub(r"\$__timeFilter\(([^)]*)\)", rf"\1 BETWEEN '{start}' AND '{end}'", sql)
    sql = re.sub(
        r"\$__timeGroupAlias\((\w+),\s*\$__interval\)",
        r'floor(extract(epoch from \1)/3600)*3600 AS "time"',
        sql,
    )
    sql = sql.replace("$__timeFrom()", f"'{start}'").replace("$__timeTo()", f"'{end}'")
    sql = sql.replace("$__interval", "1h")
    assert "$" not in sql, f"a macro this test does not expand: {sql}"
    return sql


@pytest.fixture()
def db():
    engine = create_engine(settings.database_url)
    yield engine
    engine.dispose()


@pytest.fixture()
def collected(db, collect_at: Callable[[datetime], None]) -> None:
    """Two collect cycles a day apart, so the key inventory has two snapshots."""
    with db.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES}"))
    assert CliRunner().invoke(cli.app, ["seed-prices"]).exit_code == 0
    collect_at(NOW - timedelta(days=1))
    collect_at(NOW)


def rows(db, title: str) -> list[dict[str, Any]]:
    """What the panel's query returns to Grafana's role."""
    (target,) = panel(title)["targets"]
    with db.connect() as conn:
        conn.execute(text(f"SET ROLE {READER}"))
        result = conn.exec_driver_sql(expand(target["rawSql"]))
        return [dict(row) for row in result.mappings()]


def test_the_dashboards_have_exactly_the_panels_tested_here() -> None:
    assert sorted(path.stem for path in (GRAFANA / "dashboards").iterdir()) == sorted(DASHBOARDS)
    assert sorted(p["title"] for p in all_panels()) == sorted(
        (*OVERVIEW_PANELS, *COST_PANELS, *RELIABILITY_PANELS, UNPRICED)
    )


@pytest.mark.parametrize("title", (*OVERVIEW_PANELS, *COST_PANELS))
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


def test_the_unpriced_panel_uses_the_price_of_the_day_of_the_usage(db, collected) -> None:
    """A price that has ended since still covers the usage from before it ended."""
    with db.begin() as conn:
        conn.execute(text("UPDATE price_table SET effective_to = '2026-12-18'"))
        used = dict(
            conn.execute(
                text(
                    "SELECT bucket_start >= '2026-12-18T00:00:00Z', sum(input_uncached"
                    " + input_cached + cache_creation + output_tokens) FROM usage_fact GROUP BY 1"
                )
            ).all()
        )

    try:
        assert used[False] > 0
        assert sum(row["tokens"] for row in rows(db, UNPRICED)) == used[True] > 0
    finally:
        with db.begin() as conn:
            conn.execute(text("UPDATE price_table SET effective_to = NULL"))


def test_each_cost_breakdown_adds_up_to_the_estimate(db, collected) -> None:
    with db.connect() as conn:
        estimate = conn.execute(text("SELECT sum(estimated_usd) FROM daily_cost")).scalar_one()

    assert estimate > 0
    for title in ("Estimated cost by scope", "Estimated cost by key"):
        assert sum(row["usd"] for row in rows(db, title)) == estimate, title
    reconciled = rows(db, "Reconciliation by scope and day")
    assert sum(row["estimated"] for row in reconciled) == estimate


def test_the_cost_panels_show_unpriced_usage(db, collected) -> None:
    """The usage has no scope, no key and no price, and no bill covers it."""
    add_usage(db, model="model-nobody-priced")

    (scope,) = [row for row in rows(db, "Estimated cost by scope") if "no scope" in row["scope"]]
    assert (scope["scope"], scope["usd"]) == ("openai / (no scope), unpriced usage left out", None)
    (key,) = [
        row
        for row in rows(db, "Estimated cost by key")
        if row["provider"] == "openai" and row["key"] == "(no key)"
    ]
    assert key["unpriced_tokens"] == 75
    (day,) = [
        row for row in rows(db, "Reconciliation by scope and day") if row["scope"] == "(no scope)"
    ]
    assert (day["estimated"], day["billed"], day["unpriced_tokens"]) == (None, None, 75)


def openai_error(db) -> float:
    """Friday 18 December's error on the chart; its OpenAI estimate matches the bill."""
    (row,) = [
        row
        for row in rows(db, "Reconciliation error by provider")
        if row["metric"] == "openai" and row["time"].day == 18
    ]
    return float(row["error_pct"])


def test_a_bill_without_an_estimate_shows_in_the_table_not_as_a_zero_estimate(
    db, collected
) -> None:
    add_bill(db, "2026-12-18")

    assert openai_error(db) < 0.01
    (day,) = [
        row for row in rows(db, "Reconciliation by scope and day") if row["scope"] == "(no scope)"
    ]
    assert (day["estimated"], day["billed"]) == (None, 1000)


def test_opposite_errors_do_not_cancel_on_the_chart(db, collected) -> None:
    """Moving half of one project's bill to another leaves the total as it was."""
    assert openai_error(db) < 0.01
    with db.begin() as conn:
        half = conn.execute(
            text(
                "UPDATE cost_fact SET amount_usd = amount_usd / 2 WHERE provider = 'openai'"
                " AND scope_id = 'proj_01' AND day = '2026-12-18' RETURNING amount_usd"
            )
        ).scalars()
        conn.execute(
            text(
                "INSERT INTO cost_fact (provider, day, scope_id, line_item, amount_usd)"
                " VALUES ('openai', '2026-12-18', 'proj_02', 'moved', :usd)"
            ),
            {"usd": sum(half)},
        )

    assert openai_error(db) > 10


def test_an_alert_link_opens_the_overview_dashboard() -> None:
    default_url = Settings.model_fields["dashboard_url"].default
    assert default_url.rsplit("/d/", 1)[1] == dashboard("overview")["uid"]


@pytest.mark.parametrize("name", DASHBOARDS)
def test_each_dashboard_links_to_the_others_and_keeps_the_time_range(name: str) -> None:
    links = dashboard(name)["links"]

    others = [dashboard(other)["uid"] for other in DASHBOARDS if other != name]
    assert [link["url"] for link in links] == [f"/d/{uid}" for uid in others]
    assert all(link["keepTime"] for link in links)


@pytest.fixture()
def probed(db) -> None:
    """Anthropic failed two of its last four probes. OpenAI was last probed two days ago."""
    probes = [("anthropic", 5 + 15 * n, "server_error" if n < 2 else "ok") for n in range(4)]
    probes += [("openai", 48 * 60 + 5, "ok"), ("openai", 48 * 60 + 20, "rate_limited")]
    with db.begin() as conn:
        conn.execute(text("TRUNCATE probe_result"))
        for provider, minutes_ago, outcome in probes:
            conn.execute(
                text(
                    "INSERT INTO probe_result"
                    " (provider, probed_at, outcome, latency_ms, attempt_count)"
                    " VALUES (:provider, :at, :outcome, 200, 1)"
                ),
                {
                    "provider": provider,
                    "at": NOW - timedelta(minutes=minutes_ago),
                    "outcome": outcome,
                },
            )


def test_the_availability_panel_shows_unknown_apart_from_available(db, probed) -> None:
    shown = {
        (row["provider"], row["window"]): (row["available"], row["unknown"])
        for row in rows(db, "Availability")
    }

    assert len(shown) == 6
    assert shown["anthropic", "1h"] == (50, 0)
    assert shown["openai", "24h"] == (None, 100)
    available, unknown = shown["openai", "30d"]
    assert available == 100
    assert unknown > 99


def test_the_latency_panel_shows_three_percentiles_per_window(db, probed) -> None:
    shown = {(row["provider"], row["window"]): row for row in rows(db, "Latency")}

    assert len(shown) == 6
    measured = shown["anthropic", "1h"]
    assert (measured["p50"], measured["p95"], measured["p99"]) == (200, 200, 200)
    assert shown["openai", "1h"]["p50"] is None


@pytest.mark.parametrize(
    ("title", "speed"),
    [("Fast burn rate (1 hour)", "fast"), ("Slow burn rate (24 hours)", "slow")],
)
def test_a_burn_panel_ends_at_the_current_rate_and_marks_the_alert_limit(
    db, probed, title: str, speed: str
) -> None:
    found = rows(db, title)

    assert [row["time"] for row in found] == sorted(row["time"] for row in found)
    latest = {row["metric"]: row["burn_rate"] for row in found if row["time"] == NOW}
    assert latest == {"anthropic": 50, "openai": None}

    (rule,) = [
        rule
        for rule in yaml.safe_load((GRAFANA.parent / "rules.yaml").read_text())["rules"]
        if rule["id"] == "slo.burn"
    ]
    steps = panel(title)["fieldConfig"]["defaults"]["thresholds"]["steps"]
    assert steps[-1]["value"] == rule["params"][f"{speed}_burn"]


def test_a_burn_panel_shows_an_outage_shorter_than_its_step(db, probed) -> None:
    """Points are an hour apart here, and the hour of failures ends between two of them."""
    with db.begin() as conn:
        for number in range(20):
            conn.execute(
                text(
                    "INSERT INTO probe_result (provider, probed_at, outcome, attempt_count)"
                    " VALUES ('openai', :at, :outcome, 1)"
                ),
                {
                    "at": NOW - timedelta(hours=70, minutes=5 + 15 * number),
                    "outcome": "timeout" if 10 <= number < 14 else "ok",
                },
            )

    burning = rows(db, "Fast burn rate (1 hour)")
    assert max(row["burn_rate"] or 0 for row in burning if row["metric"] == "openai") == 100


def test_the_error_mix_panel_counts_each_kind_of_failure_in_the_range(db, probed) -> None:
    assert [(row["failure"], row["probes"]) for row in rows(db, "Error mix")] == [
        ("anthropic / server_error", 2),
        ("openai / rate_limited", 1),
    ]


def test_every_panel_reads_the_database_as_the_read_only_role() -> None:
    config = yaml.safe_load((GRAFANA / "provisioning/datasources/postgres.yml").read_text())
    (source,) = config["datasources"]

    assert source["user"] == READER
    for each in all_panels():
        assert each["datasource"]["uid"] == source["uid"]
        assert all(target["datasource"]["uid"] == source["uid"] for target in each["targets"])
