# ADR-0016: The backtest measures the real cycle

Date: 2026-12-21

Issue: #46

## Context

Spec #1 asks for a table that shows, for each injected incident, whether it
alerted, the detection delay and which rule caught it. Thresholds are tuned on
one seed and reported on another, and a false-alert limit on clean data is set
before looking. Until now `src/monitor/backtest.py` returned fixed rows and
always reported zero false alerts.

ADR-0011 made every command read one clock and says a backtest needs an empty
database. ADR-0010 gave the simulator its own clock.

## Decision

1. **The backtest runs the real commands.** It calls collect, probe, rules and
   prune-raw through the CLI every 15 minutes of simulated time. The simulator
   runs in the same process, behind an HTTP transport, and reads the same
   clock. Notices go to a sink that records them.
2. **Each run gets its own empty database.** The clean month and each incident
   run separately, in parallel processes, on databases the backtest creates and
   drops. Each run first backfills usage from 1 September, so the anomaly rule
   has four weeks of history.
3. **An incident runs from a day before its window to a day after it.** The
   first fire notice in that span that names the incident's provider, and its
   key when it has one, is the detection. An alert about the whole provider,
   with no key, also counts for a key's incident. An alert the clean run also
   raises over the same days does not count.
4. **`backtest.yaml` holds the rules of the game.** It sets the seeds, the dates,
   the false-alert limit, the alerts that are true of clean data, and the known
   misses. The counting rules, the limit and the expected alerts were committed
   before the first full run. The known miss was added after the tuning run,
   which confirmed the miss issue #46 predicted.
5. **Waits do not take real time.** A probe outage's 35-second wait becomes a
   timeout at once. Collector retries happen at the same simulated moment.
6. **CI checks the table only when it can change.** The full backtest takes
   about 25 minutes on 8 cores, and an estimated 40 on CI's 4. The
   `backtest` job runs
   on every pull request, but runs the backtest only when the code, the data it
   reads, or the table changed. Pushes to `main` always run it.

## Consequences

- A rule change cannot merge with an outdated table, but a pull request that
  changes code waits about 40 minutes for the check.
- A run that crosses a collector retry sees no backoff, so the backtest cannot
  measure how retries delay a cycle.
- A cycle takes about 0.6 seconds, most of it in collect and rules. The 30
  clean days run as one sequence of 2,880 cycles, which sets the backtest's
  length.
- A new scenario needs no harness change. A new rule needs a fresh table, and a
  new miss needs an entry in `known_misses`.
- Prices start on 1 September 2026, where the backtest's history begins
  (ADR-0013).
