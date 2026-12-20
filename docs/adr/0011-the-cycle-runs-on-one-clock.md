# ADR-0011: The cycle runs on one clock

Date: 2026-12-20

Issue: #62

## Context

The backtest (#46) runs cycles through October 2026 and measures how long each incident
takes to alert. The rules in `rules.yaml` already take the current time from the
command that runs them. Many of the rows they read did not: collector runs, key inventory
snapshots, raw payloads and fetch times used the database's `now()` or
`CURRENT_DATE`. The budget projection divided by the database's day of the
month, and the probe runner read the system clock.

In a backtest, a collector run from October was stamped with today's date, so
the staleness rule never fired. A key first collected in October was not new
until today.

## Decision

1. **The command reads the clock.** `cli._utcnow` is the one place a cycle's
   command gets the time. `collect`, `rules`, `prune-raw` and `backfill` read
   it once, when they start.
2. **Writes take the time as a required argument.** The functions in
   `monitor.db.upsert` that stamp rows take `now` and store it. There is no
   default, so a caller that leaves it out fails instead of using today's
   date. A failed fetch's `collector_run` row gets the same time (ADR-0008).
3. **`probe` reads the clock more than once.** It waits a random jitter
   before each probe, and a probe's stored time is when it was sent
   (ADR-0005). The spend cap counts probes up to the current time, so it
   needs a fresh reading to see the probe sent just before.
4. **Dates are UTC.** The inventory snapshot date and the day of the month in
   the budget projection come from the time in UTC, whatever the database
   session's time zone.

## Consequences

- A test or the backtest sets one function to run a cycle at any time. The
  simulator takes its own clock (ADR-0010), and a backtest must set both.
- A backtest needs an empty database. The probe schedule and the staleness rule
  read the latest row, so rows from a later date make probes "not due" and keep
  the staleness alert quiet.
- `collector_run.started_at` and `finished_at` hold the same time, as they did
  before, so they do not show how long a fetch took.
- Cost estimates and reconciliation still choose prices by the database's
  date. #44 changes them to the price on the day of the usage.
- `sloe_metric.captured_at` still uses the database's time. The
  unfinished `slo_burn_rule` reads the system clock. No cycle runs either yet;
  #45 changes both when it adds them.
- The columns keep their `now()` defaults, so an insert that bypasses
  `monitor.db.upsert` still gets today's date.
