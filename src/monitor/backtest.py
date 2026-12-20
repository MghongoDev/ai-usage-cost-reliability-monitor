"""The backtest: run the real cycle over simulated time and judge the alerts (#46, ADR-0016).

Each run gets its own empty database (ADR-0011). It backfills usage from
`history_start`, then runs collect, probe, rules and prune-raw every 15
minutes, with the commands and the simulator reading the same clock. The
simulator runs in the same process, through an HTTP transport, so a 35-second
wait in a probe outage is reported as a timeout without anyone waiting.

`backtest.yaml` sets the seeds, the dates and what counts as a false alert.
An incident counts as caught by the first fire notice, during its window or
`follow` after it, that names its provider (and its key, when it has one),
unless the clean run on the same seed raised the same alert.

    python -m monitor.backtest --seed 7 --check   # CI: is the table unchanged?
    python -m monitor.backtest --seed 7 --write   # update docs/alert-eval.md
"""

from __future__ import annotations

import argparse
import inspect
import os
import sys
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from multiprocessing import get_context
from pathlib import Path
from typing import Any
from unittest import mock

import httpx
import yaml
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, make_url, text
from typer.testing import CliRunner

import monitor.cli as cli
from monitor import config
from monitor.collectors import anthropic as anthropic_collector
from monitor.collectors import openai as openai_collector
from monitor.collectors.anthropic import AnthropicUsageSource
from monitor.collectors.openai import OpenAIUsageSource
from monitor.probes import runner as probe_runner
from monitor.probes.runner import ProbeRunner
from monitor.rules.config import parse_duration
from monitor.rules.notify import Notice
from monitor.simulator.app import create_app
from monitor.simulator.scenarios import CollectorOutage, Scenario, load_scenarios

ROOT = Path(__file__).resolve().parents[2]
# The same steps, in the same order, as `make cycle` and the scheduled workflow.
CYCLE = ("collect", "probe", "rules", "prune-raw")
PROBE_TIMEOUT = float(inspect.signature(ProbeRunner).parameters["timeout"].default)
DOC = ROOT / "docs" / "alert-eval.md"


@dataclass(frozen=True)
class Plan:
    """What backtest.yaml sets."""

    tuning_seed: int
    report_seed: int
    false_alert_budget: int
    clean_start: datetime
    clean_days: int
    cycle_every: timedelta
    history_start: datetime
    lead: timedelta
    follow: timedelta
    expected: frozenset[tuple[str, str, str]]
    known_misses: dict[str, str] = field(default_factory=dict)


def _utc(value: Any) -> datetime:
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def load_plan(path: str | Path) -> Plan:
    raw = yaml.safe_load(Path(path).read_text())
    if int(raw["tuning_seed"]) == int(raw["report_seed"]):
        raise ValueError("the report seed must differ from the tuning seed")
    expected = frozenset(
        (entry["rule"], provider, key)
        for entry in raw["expected_on_clean_data"]
        for provider, keys in entry["keys"].items()
        for key in keys
    )
    return Plan(
        tuning_seed=int(raw["tuning_seed"]),
        report_seed=int(raw["report_seed"]),
        false_alert_budget=int(raw["false_alert_budget"]),
        clean_start=_utc(raw["clean_start"]),
        clean_days=int(raw["clean_days"]),
        cycle_every=parse_duration(str(raw["cycle_every"])),
        history_start=_utc(raw["history_start"]),
        lead=parse_duration(str(raw["lead"])),
        follow=parse_duration(str(raw["follow"])),
        expected=expected,
        known_misses={str(k): str(v) for k, v in (raw.get("known_misses") or {}).items()},
    )


@dataclass(frozen=True)
class Alert:
    """One fire notice, at the simulated time it went out."""

    at: datetime
    rule_id: str
    provider: str | None
    api_key_id: str | None
    scope_id: str | None

    @property
    def fingerprint(self) -> tuple[str, str | None, str | None, str | None]:
        return (self.rule_id, self.provider, self.api_key_id, self.scope_id)


@dataclass(frozen=True)
class Run:
    """What one run of cycles produced."""

    alerts: list[Alert]
    probe_outcomes: dict[str, dict[str, int]]
    failed_collects: int


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class _Recorder:
    """A sink that keeps fire notices instead of sending them."""

    def __init__(self, clock: _Clock) -> None:
        self.clock = clock
        self.alerts: list[Alert] = []

    def send(self, notice: Notice) -> None:
        if notice.kind == "fire":
            self.alerts.append(
                Alert(
                    self.clock(),
                    notice.rule_id,
                    notice.provider,
                    notice.api_key_id,
                    notice.scope_id,
                )
            )


def _transport(simulator: TestClient, waited: list[float]) -> httpx.MockTransport:
    """The simulator, reached in process. A wait past the probe timeout raises one.

    `simulator` must be open (used as a context manager): a closed TestClient
    starts an event loop thread for every request, which made collect about
    a third slower.
    """

    def respond(request: httpx.Request) -> httpx.Response:
        waited.clear()
        reply = simulator.request(
            request.method,
            str(request.url).removeprefix("http://sim"),
            headers=dict(request.headers),
            content=request.content,
        )
        if sum(waited) >= PROBE_TIMEOUT:
            raise httpx.ReadTimeout("the simulator waited past the probe timeout", request=request)
        return httpx.Response(reply.status_code, headers=reply.headers, content=reply.content)

    return httpx.MockTransport(respond)


def _no_wait(_seconds: float) -> None:
    return None


@contextmanager
def _wired(url: str, seed: int, scenarios: list[Scenario], clock: _Clock) -> Iterator[_Recorder]:
    """Point the CLI's clock, sources, probes, sink and database at this run.

    Everything opened or patched here is undone on the way out, in reverse.
    """
    waited: list[float] = []
    app = create_app(seed=seed, scenarios=scenarios, clock=clock, sleep=waited.append)
    recorder = _Recorder(clock)

    with ExitStack() as stack:
        transport = _transport(stack.enter_context(TestClient(app)), waited)
        engine = create_engine(url)
        stack.callback(engine.dispose)

        def source(cls: Callable[..., Any], provider: str) -> Callable[..., Any]:
            def build(**_: Any) -> Any:
                built = cls(f"http://sim/{provider}", "backtest", transport=transport)
                # A retry happens at the same simulated time. The sources take no
                # sleep argument, and adding one only for the backtest is not worth it.
                built.client._sleep = _no_wait
                return built

            return build

        def runner(**kwargs: Any) -> ProbeRunner:
            base_url = f"http://sim/{kwargs['provider']}"
            return ProbeRunner(**{**kwargs, "base_url": base_url, "transport": transport})

        patch = stack.enter_context
        patch(mock.patch.object(cli, "_utcnow", clock))
        patch(mock.patch.object(cli, "_sleep", _no_wait))
        patch(mock.patch.object(cli, "_engine", engine))
        patch(mock.patch.object(cli, "make_sink", lambda *_, **__: recorder))
        patch(
            mock.patch.object(
                anthropic_collector,
                "AnthropicUsageSource",
                source(AnthropicUsageSource, "anthropic"),
            )
        )
        patch(
            mock.patch.object(
                openai_collector, "OpenAIUsageSource", source(OpenAIUsageSource, "openai")
            )
        )
        patch(mock.patch.object(probe_runner, "ProbeRunner", runner))
        patch(mock.patch.object(config.settings, "database_url", url))
        patch(mock.patch.object(config.settings, "slack_webhook_url", ""))
        patch(mock.patch.object(config.settings, "probe_jitter_seconds", 0))
        yield recorder


def _invoke(*args: str) -> tuple[int, str]:
    """Run one command; return its exit code and, when it failed, why."""
    result = CliRunner().invoke(cli.app, list(args))
    error = result.exception
    reason = "" if error is None or isinstance(error, SystemExit) else repr(error)
    return int(result.exit_code), reason or result.output[-500:]


def _must(*args: str) -> None:
    code, reason = _invoke(*args)
    if code != 0:
        raise RuntimeError(f"monitor {' '.join(args)} failed in the backtest: {reason}")


def _migrate() -> None:
    # No file name: migrations/env.py then leaves logging alone. With one, it
    # runs fileConfig, which turns off every logger already created.
    alembic = Config()
    alembic.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(alembic, "head")


def run_cycles(
    server_url: str,
    *,
    seed: int,
    scenarios: list[Scenario],
    start: datetime,
    end: datetime,
    plan: Plan,
) -> Run:
    """Run cycles from `start` until `end` in a new database, then drop it."""
    name = f"backtest_{uuid.uuid4().hex[:12]}"
    server = make_url(server_url)
    admin = create_engine(server, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    url = server.set(database=name).render_as_string(hide_password=False)
    clock = _Clock(start)
    failed_collects = 0
    try:
        with _wired(url, seed, scenarios, clock) as recorder:
            _migrate()
            _must("seed-prices")
            _must("load-budgets")
            _must("backfill", "--days", str((start - plan.history_start).days))
            while clock.now < end:
                for step in CYCLE:
                    code, reason = _invoke(step)
                    if code == 0:
                        continue
                    if step != "collect":  # a collector outage fails collect, by design
                        raise RuntimeError(
                            f"monitor {step} failed at {clock.now.isoformat()}: {reason}"
                        )
                    failed_collects += 1
                clock.now += plan.cycle_every
            with cli._database_engine().connect() as conn:
                rows = conn.execute(
                    text("SELECT provider, outcome, count(*) FROM probe_result GROUP BY 1, 2")
                ).fetchall()
        outcomes: dict[str, dict[str, int]] = defaultdict(dict)
        for provider, outcome, count in rows:
            outcomes[provider][outcome] = count
        return Run(recorder.alerts, dict(outcomes), failed_collects)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@dataclass(frozen=True)
class IncidentResult:
    scenario: Scenario
    caught_by: str | None
    delay: timedelta | None
    also: list[str]


def detect(
    scenario: Scenario,
    alerts: list[Alert],
    clean: list[Alert],
    *,
    lead: timedelta,
    follow: timedelta,
) -> IncidentResult:
    """The first alert that names the incident and that clean data does not raise.

    A clean alert is noise only if it fired while the incident's run was
    running. One that fired weeks away cannot explain this one.
    """
    effect = scenario.effect
    key = getattr(effect, "key", None)
    until = scenario.start + scenario.duration + follow
    since = scenario.start - lead
    noise = {a.fingerprint for a in clean if since <= a.at <= until}
    hits = [
        a
        for a in sorted(alerts, key=lambda a: (a.at, a.rule_id))
        if scenario.start <= a.at <= until
        and a.provider == effect.provider
        # An alert about the whole provider, with no key, counts for a key's incident.
        and (key is None or a.api_key_id in (None, key))
        and a.fingerprint not in noise
    ]
    if not hits:
        return IncidentResult(scenario, None, None, [])
    first = hits[0]
    also = sorted({a.rule_id for a in hits} - {first.rule_id})
    return IncidentResult(scenario, first.rule_id, first.at - scenario.start, also)


def false_alerts(alerts: list[Alert], plan: Plan) -> list[Alert]:
    """Fire notices on clean data that the plan does not expect.

    An expected alert may fire once. If it resolves and fires again, the
    second notice is false: nothing in clean data changed.
    """
    seen: set[tuple[str, str, str]] = set()
    false = []
    for a in sorted(alerts, key=lambda a: (a.at, a.rule_id)):
        entry = (a.rule_id, a.provider or "", a.api_key_id or "")
        if entry in plan.expected and entry not in seen:
            seen.add(entry)
        else:
            false.append(a)
    return false


def failed_collects_unexplained(scenario_lists: list[list[Scenario]], runs: list[Run]) -> list[str]:
    """Runs where collect failed with no collector outage to explain it."""
    return [
        ", ".join(s.name for s in scenarios) or "clean data"
        for scenarios, run in zip(scenario_lists, runs, strict=True)
        if run.failed_collects and not any(isinstance(s.effect, CollectorOutage) for s in scenarios)
    ]


@dataclass(frozen=True)
class Report:
    seed: int
    incidents: list[IncidentResult]
    clean_alerts: list[Alert]
    false_alerts: list[Alert]


def _span(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    parts = [
        f"{days}d" if days else "",
        f"{hours}h" if hours else "",
        f"{minutes}m" if minutes else "",
    ]
    return " ".join(p for p in parts if p) or "0m"


def unexplained(report: Report, plan: Plan) -> list[str]:
    """Incidents missed with no rule named in backtest.yaml known_misses."""
    return [
        r.scenario.name
        for r in report.incidents
        if r.caught_by is None and r.scenario.name not in plan.known_misses
    ]


def render(report: Report, plan: Plan) -> str:
    """The table for docs/alert-eval.md."""
    lines = [
        f"Seed {report.seed}. Tuning seed {plan.tuning_seed}.",
        "",
        "| Incident | Window (UTC) | Alerted | Delay | Caught by | Also fired |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in report.incidents:
        window = f"{r.scenario.start:%d %b %H:%M}, {_span(r.scenario.duration)}"
        if r.caught_by is None or r.delay is None:
            reason = plan.known_misses.get(r.scenario.name)
            note = f"known miss: {reason}" if reason else "no reason given"
            row = ["no", "", note, ""]
        else:
            row = ["yes", _span(r.delay), r.caught_by, ", ".join(r.also)]
        lines.append("| " + " | ".join([r.scenario.name, window, *row]) + " |")
    expected = len(report.clean_alerts) - len(report.false_alerts)
    lines += [
        "",
        f"False alerts on {plan.clean_days} clean days: {len(report.false_alerts)},"
        f" with {plan.false_alert_budget} allowed. The clean run also raised"
        f" {expected} expected alerts.",
    ]
    for a in report.false_alerts:
        subject = ", ".join(x for x in (a.provider, a.api_key_id, a.scope_id) if x)
        lines.append(f"- {a.at:%d %b %H:%M}: {a.rule_id} ({subject})")
    return "\n".join(lines) + "\n"


def _job(args: tuple[str, int, list[Scenario], datetime, datetime, Plan]) -> Run:
    server_url, seed, scenarios, start, end, plan = args
    try:
        return run_cycles(
            server_url, seed=seed, scenarios=scenarios, start=start, end=end, plan=plan
        )
    except Exception as exc:
        # Some exceptions cannot be sent back to the parent process; text always can.
        names = ", ".join(s.name for s in scenarios) or "clean data"
        raise RuntimeError(f"the backtest run for {names} failed: {exc!r}") from None


def backtest(
    server_url: str, seed: int, scenarios: list[Scenario], plan: Plan, workers: int
) -> Report:
    """The clean run and one run per incident, in parallel processes."""
    clean_end = plan.clean_start + timedelta(days=plan.clean_days)
    jobs: list[tuple[str, int, list[Scenario], datetime, datetime, Plan]] = [
        (server_url, seed, [], plan.clean_start, clean_end, plan)
    ]
    jobs += [
        (server_url, seed, [s], s.start - plan.lead, s.start + s.duration + plan.follow, plan)
        for s in scenarios
    ]
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
        clean, *incidents = pool.map(_job, jobs)
    unexpected = failed_collects_unexplained([job[2] for job in jobs], [clean, *incidents])
    if unexpected:
        raise RuntimeError("collect failed with no collector outage in: " + ", ".join(unexpected))
    results = [
        detect(s, run.alerts, clean.alerts, lead=plan.lead, follow=plan.follow)
        for s, run in zip(scenarios, incidents, strict=True)
    ]
    return Report(seed, results, clean.alerts, false_alerts(clean.alerts, plan))


def _markers(seed: int) -> tuple[str, str]:
    return f"<!-- backtest seed={seed} start -->", f"<!-- backtest seed={seed} end -->"


def _with_table(doc: str, seed: int, table: str) -> str:
    begin, end = _markers(seed)
    block = f"{begin}\n{table}{end}"
    if begin not in doc:
        return doc.rstrip() + "\n\n" + block + "\n"
    head, rest = doc.split(begin, 1)
    _, tail = rest.split(end, 1)
    return head + block + tail


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m monitor.backtest", description=__doc__)
    parser.add_argument("--seed", type=int, help="default: report_seed in backtest.yaml")
    parser.add_argument("--scenarios", default=config.settings.scenarios_file)
    parser.add_argument("--plan", default=str(ROOT / "backtest.yaml"))
    parser.add_argument("--doc", default=str(DOC))
    parser.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="put the table in the doc")
    mode.add_argument("--check", action="store_true", help="fail if the doc's table differs")
    args = parser.parse_args(argv)

    plan = load_plan(args.plan)
    seed = plan.report_seed if args.seed is None else args.seed
    scenarios = load_scenarios(args.scenarios)
    report = backtest(config.settings.database_url, seed, scenarios, plan, args.workers)
    table = render(report, plan)
    print(table, end="")

    doc_path = Path(args.doc)
    doc = doc_path.read_text()
    updated = _with_table(doc, seed, table)
    if args.write:
        doc_path.write_text(updated)
    elif args.check and updated != doc:
        print(f"[backtest] the seed {seed} table in {doc_path} is out of date", file=sys.stderr)
        return 1
    failed = False
    if len(report.false_alerts) > plan.false_alert_budget:
        print("[backtest] more false alerts than the budget allows", file=sys.stderr)
        failed = True
    missed = unexplained(report, plan)
    if missed:
        names = ", ".join(missed)
        print(
            f"[backtest] missed with no rule in backtest.yaml known_misses: {names}",
            file=sys.stderr,
        )
        failed = True
    if failed:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
