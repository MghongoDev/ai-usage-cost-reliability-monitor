# ADR-0010: How the simulator applies scenarios

Date: 2026-12-18

Issue: #38

## Context

Spec #1 lists seven scenarios for the simulator to inject: a runaway loop,
a new model, a slow drift, a provider outage, a collector outage, a dormant
key and a cache-hit collapse. Each has a start, a duration and its ground
truth. The backtest needs them to show in the simulator's responses with a
fixed seed, and needs every response outside the scenarios to match a clean
baseline for that seed.

Before this ticket, the scenarios were a Python list that no endpoint read.
The simulator's random draws depended on the timestamp alone, so `SEED`
changed nothing.

The scenarios act on two kinds of time. Usage effects change what a usage
report says happened in an hour. A collector fetches that hour later, often
more than once. Outages change how the provider answers a request, whatever
hours the request asks about.

## Decision

1. **Scenarios live in `scenarios.yaml`**, one effect each. A window runs
   from `start` until start plus `duration`, and no effect repeats those
   times. A strict loader rejects an unknown effect type, a missing field or
   a duplicate name, so a typo stops the simulator.
2. **Usage effects follow bucket time.** An effect changes a usage bucket
   whose start falls inside its window, whatever time the request arrives.
   Re-fetching an hour returns the same data.
3. **Outages follow request time.** An outage applies to a request that
   arrives inside its window, by the clock `create_app` is given. The
   default clock is the current UTC time; tests and the backtest pass their
   own.
4. **Every draw includes the seed.** The same seed gives the same data;
   another seed gives different data. `create_app(scenarios=[])` serves the
   clean baseline.
5. **A probe outage waits instead of timing out by itself.** A share of
   requests waits `delay_seconds`, longer than the 30-second probe timeout;
   the rest get a 500. The app is given the function it waits with, so tests
   record the wait instead of sleeping.
6. **The shipped windows do not overlap**, so each alert in a backtest maps
   to one scenario.

## Consequences

- A collector that re-pulls a trailing window sees an incident's usage on
  every pull, as it would from a real provider.
- With the default clock, the October 2026 outages never fire; only usage
  effects show when the simulator runs as a service today. The backtest
  must pass a clock that moves through the windows.
- A daily usage bucket changes only when its midnight start falls inside a
  window, so a window shorter than a day can miss daily buckets.
- Spec #1 also asks for injectable latency and 429s on the message
  endpoints. None of the seven scenarios needs them, so no effect returns a
  429 or adds latency short of the timeout yet. A `rate_limit` or `latency`
  effect would sit beside `probe_outage`.
- Bills follow the usage served (ADR-0013), so a runaway loop raises billed
  cost as well as usage. The `new_model` scenario's model is billed but has no
  price, so reconciliation shows its tokens as unpriced.
- No scenario changes the key inventory. The dormant key is already listed,
  and Anthropic keys carry no last-used time to change.
- A new effect type needs a model in the loader, a branch where it applies,
  and a row in `docs/reference/scenarios.md`.
