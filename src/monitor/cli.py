"""CLI entrypoint for the monitor.

Commands:
- collect    Fetch usage / inventory / costs from a provider into the data store.
- probe      Send canary probes to a provider and store the results.
- rules      Evaluate the rules in rules.yaml and send alert notices (#39, ADR-0003).
- prune-raw  Delete raw payloads older than the retention period (#36, ADR-0004).
- check-cycle Fail unless the cycle that just ran left data behind (#48).
- seed-prices Load the researched prices into price_table (#37, ADR-0005).
- load-budgets Load the monthly budgets in budgets.yaml (#44, ADR-0013).
- set-grafana-password Set the password Grafana's read-only role logs in with (#43, ADR-0012).
- run        Run the monitor's HTTP API (planned: separate phase).
- backfill   Seed historical usage (planned: separate phase).

Issue: #35. Writing commands own a transaction that commits on success and
rolls back on failure, so a completed command leaves rows behind. A cycle's
commands read the time from `_utcnow` and stamp their rows with it (#62, ADR-0011).
"""

from __future__ import annotations

import random
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

import typer
from psycopg import sql
from sqlalchemy import Engine, create_engine, make_url
from sqlalchemy.engine import Connection as SAConnection

import monitor.config as config
from monitor.budgets import load_budgets
from monitor.collectors import anthropic, openai
from monitor.collectors.base import UsageSource
from monitor.collectors.cost import seed_price_table
from monitor.cycle_check import missing_data
from monitor.db.upsert import (
    log_unknown_fields,
    prune_raw_payloads,
    record_collector_run,
    replace_budgets,
    run_collection,
    run_cost_collection,
    upsert_key_inventory_rows,
    upsert_price_rows,
    upsert_usage_rows,
)
from monitor.probes import budget as probe_budget
from monitor.probes import runner as probe_runner
from monitor.probes import schedule as probe_schedule
from monitor.rules.config import load_rules
from monitor.rules.engine import evaluate_rule
from monitor.rules.notify import Notice, make_sink
from monitor.rules.registry import RULE_TYPES

app = typer.Typer(help="Monitor CLI: collect usage, run probes, evaluate rules.")

COLLECT_WINDOW_DAYS = 1

PROVIDERS = ("anthropic", "openai")

# Grafana's database password when none is set, for a database on this machine.
LOCAL_GRAFANA_PASSWORD = "grafana"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")

_engine: Engine | None = None


def _database_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = create_engine(config.settings.database_url)
    return _engine


_sleep = time.sleep


def _utcnow() -> datetime:
    return datetime.now(UTC)


def nonempty_or_default(key: str) -> str:
    """Return a usable admin or probe key: the supplied key, or a default if empty."""
    return key or "monitor"


@app.command()
def collect(
    provider: str = typer.Option(
        "all",
        "--provider",
        "-p",
        case_sensitive=False,
        help="Provider to collect: anthropic, openai, or all.",
    ),
    days: int = typer.Option(
        2, "--days", "-d", help="Collect today and the N days before it, in UTC."
    ),
) -> None:
    """Fetch usage and inventory from the providers into the data store."""
    now = _utcnow()
    with _database_engine().begin() as conn:
        providers: tuple[str, ...] = tuple(PROVIDERS)
        if provider in PROVIDERS:
            providers = (provider,)
        elif provider != "all":
            raise typer.BadParameter(f"unknown provider {provider!r}")
        for p in providers:
            _collect_provider(conn, p, days, now)


def _collect_provider(conn: SAConnection, provider: str, days: int, now: datetime) -> None:
    source: UsageSource
    if provider == "anthropic":
        source = anthropic.AnthropicUsageSource(
            base_url=config.settings.anthropic_base_url,
            admin_key=nonempty_or_default(config.settings.anthropic_admin_key),
        )
    else:
        source = openai.OpenAIUsageSource(
            base_url=config.settings.openai_base_url,
            admin_key=nonempty_or_default(config.settings.openai_admin_key),
        )
    # Start at midnight UTC: a bill covers a whole day, so a day fetched in part
    # would look under-estimated in reconciliation (#44, ADR-0013).
    today = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    window = ((today - timedelta(days=days)).isoformat(), now.isoformat())
    rows = run_collection(conn, source, window, now=now)
    cost_rows = run_cost_collection(conn, source, window, now=now)
    key_rows = upsert_key_inventory_rows(conn, source.list_keys(), now=now)
    typer.echo(
        f"[collect] {provider}: wrote {rows} usage rows, {cost_rows} cost rows, {key_rows} key rows"
    )


@app.command()
def probe() -> None:
    """Run canary probes against each provider and store the results."""
    s = config.settings
    for provider in ("anthropic", "openai"):
        probe_key = getattr(s, f"{provider}_probe_key")
        if probe_key and probe_key == getattr(s, f"{provider}_admin_key"):
            # Probes must never carry admin rights (#37, ADR-0005).
            typer.echo(
                f"[probe] {provider.upper()}_PROBE_KEY is the admin key; "
                "set a key that can only call the message API",
                err=True,
            )
            raise typer.Exit(code=1)
    with _database_engine().begin() as conn:
        jobs = (
            ("anthropic", s.anthropic_base_url, s.anthropic_probe_key, s.anthropic_probe_model),
            ("openai", s.openai_base_url, s.openai_probe_key, s.openai_probe_model),
        )
        for provider, base_url, probe_key, model in jobs:
            # Read per provider: the cap must count the probe sent just before.
            now = _utcnow()
            if not probe_schedule.is_due(conn, provider, now, s.probe_interval_minutes):
                typer.echo(
                    f"[probe] {provider}: not due (one every {s.probe_interval_minutes} min)"
                )
                continue
            skip = probe_budget.check(conn, provider, model, now, s.probe_daily_cap_usd)
            if skip is not None:
                probe_budget.record_skip(conn, skip, now)
                spent = "unknown" if skip.spent_usd is None else f"{skip.spent_usd:.6f}"
                typer.echo(
                    f"[probe] {provider}: skipped ({skip.reason}; "
                    f"spent {spent} of {skip.cap_usd:.6f} USD today)"
                )
                continue
            _sleep(random.uniform(0, s.probe_jitter_seconds))
            runner = probe_runner.ProbeRunner(
                provider=provider,
                base_url=base_url,
                api_key=nonempty_or_default(probe_key),
                model=model,
                conn=conn,
                clock=_utcnow,
            )
            result = runner.probe_once()
            typer.echo(
                f"[probe] {provider}: {result['outcome']} "
                f"({result['latency_ms']}ms, status {result['status_code']})"
            )


@app.command()
def rules(
    rules_file: Annotated[
        Path | None,
        typer.Option(
            "--rules-file",
            help="Rules to evaluate. Defaults to the RULES_FILE setting (rules.yaml).",
        ),
    ] = None,
) -> None:
    """Evaluate the rules in the rules file, store alert state, then send notices.

    Each rule runs inside its own savepoint, so one failing rule does not stop
    the others; the command exits 1 when any rule failed. Notices are sent only
    after the transaction commits (ADR-0003).
    """
    specs = load_rules(rules_file or Path(config.settings.rules_file), known_types=RULE_TYPES)
    now = _utcnow()
    notices: list[Notice] = []
    failed: list[str] = []
    with _database_engine().begin() as conn:
        for spec in specs:
            savepoint = conn.begin_nested()
            try:
                findings = RULE_TYPES[spec.type](conn, spec.params, now)
                notices += evaluate_rule(conn, spec, findings, now)
            except Exception as exc:  # noqa: BLE001 - one rule must not stop the rest
                savepoint.rollback()
                failed.append(spec.id)
                typer.echo(f"[rules] {spec.id} failed: {exc}")
            else:
                savepoint.commit()

    sink = make_sink(
        config.settings.slack_webhook_url,
        dashboard_url=config.settings.dashboard_url,
        runbook_base_url=config.settings.runbook_base_url,
    )
    for notice in notices:
        sink.send(notice)
    typer.echo(f"[rules] evaluated {len(specs) - len(failed)} of {len(specs)} rules")
    if failed:
        raise typer.Exit(code=1)


@app.command()
def run(
    host: str = typer.Option(
        "127.0.0.1",
        "--host",
        help="Address to bind the control-plane HTTP API.",
    ),
    port: int = typer.Option(
        8002,
        "--port",
        help="Port to bind the control-plane HTTP API.",
    ),
) -> None:
    """Run the monitor's control-plane HTTP API, serving usage, cost, and metrics."""
    from monitor.server import MonitorAPI

    app = MonitorAPI(config.settings.database_url).app
    typer.echo(f"[run] serving the monitor API on http://{host}:{port}")
    import uvicorn

    uvicorn.run(app, host=host, port=port)


@app.command("prune-raw")
def prune_raw() -> None:
    """Delete raw payloads older than the retention period. Runs every cycle."""
    days = config.settings.raw_payload_retention_days
    with _database_engine().begin() as conn:
        deleted = prune_raw_payloads(conn, _utcnow(), days)
    typer.echo(f"[prune-raw] deleted {deleted} raw payloads older than {days} days")


@app.command("check-cycle")
def check_cycle() -> None:
    """Exit 1 unless each provider has usage, cost and a successful probe from the last hour."""
    with _database_engine().connect() as conn:
        missing = missing_data(conn, PROVIDERS, _utcnow())
    for line in missing:
        typer.echo(f"[check-cycle] {line}", err=True)
    if missing:
        raise typer.Exit(code=1)
    typer.echo("[check-cycle] ok: each provider has usage, cost and a successful probe")


@app.command("seed-prices")
def seed_prices() -> None:
    """Load the researched prices into price_table. Safe to run again."""
    with _database_engine().begin() as conn:
        count = upsert_price_rows(conn, seed_price_table())
    typer.echo(f"[seed-prices] loaded {count} price rows")


@app.command("load-budgets")
def load_budgets_command(
    budgets_file: Annotated[
        Path | None,
        typer.Option(
            "--budgets-file",
            help="Budgets to load. Defaults to the BUDGETS_FILE setting (budgets.yaml).",
        ),
    ] = None,
) -> None:
    """Make the stored budgets match the budgets file. Safe to run again."""
    budgets = load_budgets(budgets_file or Path(config.settings.budgets_file))
    with _database_engine().begin() as conn:
        replace_budgets(conn, budgets)
    typer.echo(f"[load-budgets] loaded {len(budgets)} budgets")


@app.command("set-grafana-password")
def set_grafana_password() -> None:
    """Set the password of Grafana's read-only role. Safe to run again.

    A local database falls back to a well-known password, so a fresh clone
    needs no setup. Any other database must be given one (ADR-0012).
    """
    password = config.settings.grafana_db_password
    if not password:
        if make_url(config.settings.database_url).host not in LOCAL_HOSTS:
            typer.echo(
                "[set-grafana-password] set GRAFANA_DB_PASSWORD: this database is not local",
                err=True,
            )
            raise typer.Exit(code=1)
        password = LOCAL_GRAFANA_PASSWORD
    # ALTER ROLE takes no bind parameters, so psycopg quotes the password.
    statement = sql.SQL("ALTER ROLE grafana_reader PASSWORD {}").format(sql.Literal(password))
    with _database_engine().begin() as conn:
        # The driver's own cursor, so a % in the password is not read as a parameter.
        conn.connection.cursor().execute(statement)
    typer.echo("[set-grafana-password] set the password for grafana_reader")


def _usage_source(provider: str) -> UsageSource:
    """Build a usage source for a provider (simulator or real API)."""
    if provider == "anthropic":
        return anthropic.AnthropicUsageSource(
            base_url=config.settings.anthropic_base_url,
            admin_key=nonempty_or_default(config.settings.anthropic_admin_key),
        )
    return openai.OpenAIUsageSource(
        base_url=config.settings.openai_base_url,
        admin_key=nonempty_or_default(config.settings.openai_admin_key),
    )


@app.command()
def backfill(
    days: int = typer.Option(90, "--days", "-d", help="Backfill the trailing N days of usage."),
) -> None:
    """Re-pull historical usage windows and upsert them idempotently.

    Every run produces the same row counts, so a backfill can be repeated.
    """
    with _database_engine().begin() as conn:
        now = _utcnow()
        for offset in range(days, 0, -1):
            start = now - timedelta(days=offset)
            window_end = now - timedelta(days=offset - 1)
            window = (start.isoformat(), window_end.isoformat())
            for provider in PROVIDERS:
                source = _usage_source(provider)
                rows, unknown = source.fetch_usage(window, bucket_width="1h")
                upsert_usage_rows(conn, rows, now=now)
                log_unknown_fields(provider, source.usage_endpoint, unknown)
                record_collector_run(
                    conn,
                    source="backfill",
                    window_start=start.isoformat(),
                    window_end=window_end.isoformat(),
                    rows_written=len(rows),
                    unknown_fields=unknown,
                    success=True,
                    now=now,
                )
        typer.echo(f"[backfill] wrote historical usage for the trailing {days} days")


if __name__ == "__main__":  # pragma: no cover
    app()
