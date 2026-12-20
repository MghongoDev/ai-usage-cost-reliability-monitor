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

```bash
make install     # uv sync
make up          # Postgres, the simulator and Grafana via docker compose
make migrate     # alembic upgrade head, load model prices, set Grafana's password
```

Then run the loop end to end:

```bash
make demo        # up, migrate, collect, run the control plane
```

`make demo` serves the HTTP control plane on `http://127.0.0.1:8002`. See the
[Quick start](docs/tutorials/quickstart.md) tutorial for a step-by-step
walkthrough, and [First collection cycle](docs/tutorials/first-collection-cycle.md)
for a working example.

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

The GitHub Actions scheduler runs `collect`, `probe`, `rules` and `prune-raw`
on a cron. Grafana reads Postgres directly, as a role that cannot write; Compose
runs it locally, and a free Render service will host it (#49). The scheduler also pings a dead-man's switch when a cycle completes
without error.

## Configuration

Copy `.env.example` to `.env` and edit the values. The fields that matter most:

| Variable | Purpose | Default |
| --- | --- | --- |
| `DATABASE_URL` | Postgres connection string | `postgresql://monitor:***@localhost:55434/monitor` |
| `ANTHROPIC_ADMIN_KEY` / `OPENAI_ADMIN_KEY` | Admin keys; the simulator ignores them | empty |
| `GRAFANA_DB_PASSWORD` | Password of Grafana's read-only database role; a database that is not local needs one | empty |
| `SLACK_WEBHOOK_URL` | Where alerts are posted; empty means the console sink | empty |
| `HEALTHCHECKS_PING_URL` | Dead-man's switch URL (unused). The scheduler's notify job pings healthchecks via the repository secret `HEALTHCHECKS_IO_URL`. | empty |
| `SEED` | Simulator seed for reproducible data | `42` |
| `SCENARIOS_FILE` | The scenarios the simulator injects | `scenarios.yaml` |

See [Configuration reference](docs/reference/config.md) for the full list and the
environment file.

## Project status

Tracers 01 through 32 and Phase 1 through 6 are complete. The tracker's only open
item is issue #1 (Spec), the originating spec for the monitor's control-plane
HTTP API. See the
[tracer-bullet plan on GitHub](https://github.com/MghongoDev/ai-usage-cost-reliability-monitor/issues)
and the [issue tracker docs](docs/agents/issue-tracker.md).

## Monitoring cost

The deployed instance runs on Render free tiers and GitHub Actions, so the
approximate monthly cost is $0.
