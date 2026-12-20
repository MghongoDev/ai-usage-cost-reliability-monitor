# AI Usage, Cost, and Reliability Monitor

A self-hosted monitor for an organization's AI platforms. It pulls usage, cost,
and key inventory from the Anthropic and OpenAI admin APIs, runs its own canary
probes to measure availability and latency, attributes cost down to the API-key
level, and raises alerts when spend, usage, or reliability looks wrong. Each
alert links to a runbook.

**Simulator-first.** No vendor admin keys are required. A bundled simulator
imitates both providers' admin and usage endpoints, including their awkward
behaviors, so the system runs from a fresh clone.

## Quick start

You need [uv](https://github.com/astral-sh/uv), Docker with Compose, and `make`.

```bash
make demo
```

This starts the services, creates the database, runs one full cycle and prints
where to look:

| Service | Address | Started by |
| --- | --- | --- |
| Grafana | <http://localhost:3000/d/overview> | `make demo` |
| Simulator | <http://localhost:8001/docs> | `make demo` |
| Postgres | `localhost:55434` | `make demo` |
| Control plane (HTTP API) | <http://127.0.0.1:8002/docs> | `make run` |

`make down` stops it. The [Quick start](docs/tutorials/quickstart.md) tutorial
explains each step, and
[First collection cycle](docs/tutorials/first-collection-cycle.md) runs a cycle
one command at a time.

## What it does

| Concern | Source |
| --- | --- |
| Usage and token counts | Anthropic / OpenAI usage reports |
| Cost, in USD | Anthropic / OpenAI cost reports |
| Key and scope inventory | Admin API key and workspace listings |
| Availability and latency | Canary probes against each provider |
| Per-key cost estimate | Usage x the price table, reconciled against cost reports |
| Alerts on spend, usage, or reliability | Rules listed in `rules.yaml`, evaluated each cycle |

## Architecture

- `src/monitor/` — the monitor package: CLI, database, collectors, probes, rules,
  and the HTTP control plane. The collectors' retries, window chunks and raw
  payload retention follow
  [ADR-0004](docs/adr/0004-provider-limits-retries-and-raw-payload-retention.md).
  Probe keys, the probe spend cap and the probe schedule follow
  [ADR-0005](docs/adr/0005-probe-keys-spend-cap-and-schedule.md), and the usage
  anomaly score follows [ADR-0006](docs/adr/0006-per-key-usage-anomaly-score.md).
  The inventory and governance rules follow
  [ADR-0007](docs/adr/0007-inventory-and-governance-rules.md). A failed fetch
  keeps its `collector_run` row after the cycle rolls back
  ([ADR-0008](docs/adr/0008-failed-fetch-rows-outlive-the-cycle-rollback.md)).
  The self-check alerts for stale collectors and the probe spend cap follow
  [ADR-0009](docs/adr/0009-monitor-self-check-alerts.md). Every command in a
  cycle takes the time from one clock, so a cycle can run at a past time
  ([ADR-0011](docs/adr/0011-the-cycle-runs-on-one-clock.md)). Estimated cost,
  reconciliation and budget alerts follow
  [ADR-0013](docs/adr/0013-cost-is-priced-by-day-and-reconciled-in-views.md).
  Availability, latency and the burn alert follow
  [ADR-0014](docs/adr/0014-provider-health-comes-from-probes.md).
- `src/monitor/simulator/` — the bundled provider simulator.
- `scenarios.yaml` — the incidents the simulator injects
  ([scenarios reference](docs/reference/scenarios.md),
  [ADR-0010](docs/adr/0010-scenario-windows-and-effects.md)).
- `migrations/` — Alembic migrations for the database schema.
- `grafana/` — the Grafana data source and dashboards
  ([guide](grafana/README.md),
  [ADR-0012](docs/adr/0012-grafana-reads-postgres-as-a-read-only-role.md)).
- `rules.yaml` — the rules the `rules` command evaluates, each with its
  lifecycle settings and runbook ([ADR-0003](docs/adr/0003-alert-lifecycle.md)).
- `budgets.yaml` — each scope's monthly budget in USD. `make migrate` loads it.
- `docs/` — this documentation set (tutorials, how-to guides, reference, explanation).
  Alert runbooks are how-to guides, in `docs/how-to/runbooks/`.
- `GLOSSARY.md` — domain vocabulary.

Every pull request must pass the tests, one real cycle and a security scan
([ADR-0015](docs/adr/0015-checks-that-block-a-merge.md),
[how to fix a failing check](docs/how-to/fix-a-failing-check.md)).

The GitHub Actions scheduler runs `collect`, `probe`, `rules` and `prune-raw`
on a cron, then checks that they stored data. Grafana reads Postgres directly,
as a role that cannot write; Compose
runs it locally, and a free Render service will host it (#49). The scheduler also pings a dead-man's switch when a cycle completes
without error.

## Configuration

The defaults suit a local run. To change one, copy `.env.example` to `.env` and
edit it. The fields that matter most:

| Variable | Purpose | Default |
| --- | --- | --- |
| `DATABASE_URL` | Postgres connection string | `postgresql://monitor:***@localhost:55434/monitor` |
| `ANTHROPIC_ADMIN_KEY` / `OPENAI_ADMIN_KEY` | Admin keys; the simulator ignores them | empty |
| `GRAFANA_DB_PASSWORD` | Password of Grafana's read-only database role; a database that is not local needs one | empty |
| `SLACK_WEBHOOK_URL` | Where alerts are posted; empty means the console sink | empty |
| `HEALTHCHECKS_PING_URL` | Dead-man's switch URL (unused). The scheduled workflow's last step pings healthchecks via the repository secret `HEALTHCHECKS_IO_URL`. | empty |
| `SEED` | Simulator seed for reproducible data | `42` |
| `SCENARIOS_FILE` | The scenarios the simulator injects | `scenarios.yaml` |

See [Configuration reference](docs/reference/config.md) for the full list and the
environment file.

## Project status

The [backtest](docs/alert-eval.md) catches six of the seven injected incidents
within 15 minutes to 4 days, with no false alerts in 30 clean days. The seventh,
a drop in cache hits, needs a rule the monitor does not have yet.

Phases 1 to 6 are complete. Phase 7 closes the gaps found when the code was
checked against the spec (#1), and its checklist is
[issue #34](https://github.com/MghongoDev/ai-usage-cost-reliability-monitor/issues/34).
Still to come:

- the Render deployment (#49). Until then each scheduled run starts with an
  empty database.
- the weekly report and other operations jobs on collected data (#50)

Nothing has run against the real Anthropic or OpenAI APIs yet: not collection,
cost reports, key inventory or probes. The tests, the demo and the scheduled
workflow all use the simulator. Expect to find differences the first time you
use real keys.

## Monitoring cost

Render's free tiers and GitHub Actions will host the deployed monitor (#49), so
it should cost about $0 a month. Probes against the real providers would add
about $0.01 a month. `PROBE_DAILY_CAP_USD` stops them at $0.50 a day.
