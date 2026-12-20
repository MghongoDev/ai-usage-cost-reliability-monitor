# Architecture decision records

The ADRs below govern the deployment, the data flow, the alert lifecycle and
the collectors' requests to the providers.

## ADR 0001: GitHub Actions cron drives collection, Render serves Grafana

- Source: `docs/adr/0001-gh-actions-cron-render-grafana.md`

GitHub Actions is the scheduler and CI runner. A cron workflow runs every
15 minutes and executes `collect`, `probe`, and `rules` as separate jobs,
each against a service container running PostgreSQL. A separate free Render
service runs Grafana against the database.

The extra cost is the database and network hops per cycle.

## ADR 0002: Deployment architecture

- Source: `docs/adr/0002-deployment-architecture.md`

The system is split into two free-service tiers: GitHub Actions for the
scheduler, Render for Grafana. The database is a Postgres 18 container
started by compose locally and a managed Postgres on Render for Grafana.

The database stays in the workflow container so the cycle is fast and the
blast radius is small. Grafana runs where it is read, not where the data is
written.

## ADR 0003: Alert lifecycle

- Source: `docs/adr/0003-alert-lifecycle.md`

Rules are listed in `rules.yaml`. A rule returns the subjects whose condition
holds now; the engine keeps each alert's state in `alert_event` and decides
when to send a fire notice, a reminder or a resolve notice. Notices go out
after the database commit, so a restart never resends one. The cost is that a
crash between commit and send loses that notice.

## ADR 0004: Collector request limits, retries and raw payload retention

- Source: `docs/adr/0004-provider-limits-retries-and-raw-payload-retention.md`

The collectors retry only 429 and 5xx. They wait for Retry-After or, without
one, an exponential backoff with jitter, and never retry sooner than the
provider asks. They split long windows, starting at a bucket boundary, to
each provider's bucket limit, and each request asks for the largest page.
`prune-raw` runs every cycle and deletes raw payloads older than 14 days.
The cost is that a Retry-After over 60 seconds, or a network error, fails
the run, and the next cycle re-pulls the window.

## ADR 0005: Probe keys, the daily probe spend cap and the probe schedule

- Source: `docs/adr/0005-probe-keys-spend-cap-and-schedule.md`

Probes use a probe key and one of each provider's own models, never an admin
key. `seed-prices` loads the prices, and `probe` stops for the day once the
estimated probe spend reaches $0.50. Skips go in `probe_skip`, so they do not
count as outages. Each provider is probed every 15 minutes, after up to
30 seconds of random wait. The cost is that a 1-hour window holds only four
results, so one failed probe moves it by 25 points.

## ADR 0006: The per-key usage anomaly score

- Source: `docs/adr/0006-per-key-usage-anomaly-score.md`

The usage anomaly rule scores each key's last completed hour by its tokens,
against the same hour in the previous four weeks, with the median and a
floored MAD. An idle hour counts as 0 tokens once the key has been seen. A key
needs three weeks of history before it is scored, and only
rises alert. The cost is that a new key is not covered by this rule, and a
key with a perfectly steady baseline needs a rise of about 26% to alert.

## ADR 0007: Inventory and governance rules

- Source: `docs/adr/0007-inventory-and-governance-rules.md`

A key is seen at the earliest of its creation time, first inventory fetch and
first hourly usage row; a model at its first usage row. New entity and dormant key alerts judge that against all
stored history, and unused key alerts against the latest snapshot. Each rule
stays quiet until the provider has enough history, so an empty database does
not alert on every key. The windows are 14 days, inside the 30-day retention.

## ADR 0008: A failed fetch's collector_run row outlives the cycle's rollback

- Source: `docs/adr/0008-failed-fetch-rows-outlive-the-cycle-rollback.md`

A collect cycle keeps its data all-or-nothing. When a usage or cost fetch
fails, the runner writes its `collector_run` row on a separate connection, so
the failure stays on record after the cycle's transaction rolls back.

## ADR 0009: Monitor self-check alerts

- Source: `docs/adr/0009-monitor-self-check-alerts.md`

The staleness rule checks a list of collector sources in `rules.yaml`, each
by its exact name, and fires when one has no successful run within an hour.
Backfill runs never count. The probe cap alert holds for the UTC day the cap
was reached, since the cap only resets at midnight UTC.

## ADR 0010: How the simulator applies scenarios

- Source: `docs/adr/0010-scenario-windows-and-effects.md`

Scenarios live in `scenarios.yaml`. Usage effects change the buckets that
start inside a window; outages change the requests that arrive inside it,
by the clock the simulator is given. Every random draw includes the seed.

## ADR 0011: The cycle runs on one clock

- Source: `docs/adr/0011-the-cycle-runs-on-one-clock.md`

Each command reads the time from one function and passes it to everything it
writes and compares. The backtest can then run a cycle at a past time and get
the rows and alerts that cycle would have produced.

## ADR 0012: Grafana reads Postgres as a read-only role

- Source: `docs/adr/0012-grafana-reads-postgres-as-a-read-only-role.md`

Panels query the database with SQL, as a role that can read every table except
`raw_payload` and write none. The migration creates the role, and a separate
command sets its password from the environment.

## ADR 0013: Cost is priced by day and reconciled in database views

- Source: `docs/adr/0013-cost-is-priced-by-day-and-reconciled-in-views.md`

Two database views price each day's usage at that day's prices and set every
scope's estimate beside its bill. The simulator bills the usage it serves, at
its own rates, so a wrong price shows up as an error. Budgets come from
`budgets.yaml`, and a rule projects billed spend to the end of the month. The
known gap is Anthropic's one-hour cache writes, which put its estimate about 1%
under the bill.

## ADR 0014: Provider health comes from probes, and the burn alert has two windows

- Source: `docs/adr/0014-provider-health-comes-from-probes.md`

One database function turns probes into availability, latency percentiles and
burn rate, for any window and any time. Only the provider's own failures count
as down. An hour without a usable probe result is unknown. The alert fires when
the last hour or the last day burns the 1% error budget too fast. The cost is
that it can stay open for up to a day after a long outage ends.

## ADR 0015: Three CI checks block a merge to main

- Source: `docs/adr/0015-checks-that-block-a-merge.md`

A merge needs the tests, one real cycle and the security scan to pass.
`check-cycle` judges the cycle by the rows it stored. High and critical findings
fail the scan unless `.trivyignore.yaml` accepts them with a reason and an end
date. The cost is that a newly published vulnerability can block an unrelated
pull request.

## ADR 0016: The backtest measures the real cycle

- Source: `docs/adr/0016-the-backtest-measures-the-real-cycle.md`

The backtest runs collect, probe, rules and prune-raw every 15 minutes of
simulated time, each incident and the clean month in its own empty database.
`backtest.yaml` sets the seeds, the false-alert limit and the known misses. CI
checks the table when a pull request can change it. The cost is a 40-minute
check on those pull requests.

## Index

| ADR | Decision |
| --- | --- |
| 0001 | GitHub Actions cron drives collection; Render serves Grafana |
| 0002 | Deployment architecture: GitHub Actions scheduler + Render free services |
| 0003 | Alert lifecycle: rules in YAML, state in alert_event, notices sent after commit |
| 0004 | Collector request limits, retries and raw payload retention |
| 0005 | Probe keys, the daily probe spend cap and the probe schedule |
| 0006 | The per-key usage anomaly score |
| 0007 | Inventory and governance rules |
| 0008 | A failed fetch's collector_run row outlives the cycle's rollback |
| 0009 | Monitor self-check alerts |
| 0010 | How the simulator applies scenarios |
| 0011 | The cycle runs on one clock |
| 0012 | Grafana reads Postgres as a read-only role |
| 0013 | Cost is priced by day and reconciled in database views |
| 0014 | Provider health comes from probes, and the burn alert has two windows |
| 0015 | Three CI checks block a merge to main |
| 0016 | The backtest measures the real cycle |

## Related

- The README describes the components at a glance.
- The control-plane reference documents the HTTP API.
