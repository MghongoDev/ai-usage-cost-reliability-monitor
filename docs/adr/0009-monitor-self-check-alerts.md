# ADR-0009: Monitor self-check alerts

Date: 2026-12-18

Issue: #42

## Context

Spec #1 asks for an alert when a collector's data goes stale, so that a
quiet dashboard is not mistaken for a quiet day. It also says the daily
probe spend cap stops probing and raises an alert. Both alerts report the
monitor's own failures, not a provider's.

Each usage fetch and each cost fetch writes its own `collector_run` row,
with `source` set to `<provider>.usage` or `<provider>.cost` (#54). A
backfill writes `backfill`. The probe command writes a `probe_skip` row with
reason `spend_cap` when the cap stops a probe, and the cap counts spend per
UTC day (ADR-0005).

Three choices were open:

- Which sources the staleness rule checks: the sources found in
  `collector_run`, or a list in `rules.yaml`.
- How long a source may go without a successful run.
- How long the cap alert lasts once the cap is reached.

## Decision

1. **The staleness rule checks a listed set of sources.** The `absence` rule
   type takes a `sources` list. `rules.yaml` lists `anthropic.usage`,
   `anthropic.cost`, `openai.usage` and `openai.cost`. The rule matches each
   by its exact name, and `backfill` runs never count. A listed source with no
   successful run at all fires.
2. **A source is stale after one hour.** `max_age` is 1h, about four missed
   cycles. The rule fires on its first evaluation and resolves after two
   clean ones.
3. **The cap alert lasts for the UTC day.** The `probe_cap` rule type fires
   for each provider with a `spend_cap` skip since midnight UTC, and the
   alert resolves once a new UTC day begins. An `unpriced` skip does not
   count as a cap skip.

## Consequences

- A fresh cost run cannot hide a stalled usage collector, and a backfill
  cannot hide a stalled cycle.
- A collector that has never run, or stops writing rows, still alerts,
  because the list says what should exist.
- A new provider or a new kind of fetch needs its sources added to the list
  in `rules.yaml`. Until then, nothing watches it.
- A fresh database with no collector runs fires the staleness alert for every
  source on the first evaluation. The scheduled cycle runs `collect` before
  `rules`, so a working deploy does not see it.
- GitHub's scheduler often starts runs late. One hour allows for that, at the
  cost of up to an hour's delay before a real outage alerts.
- The cap alert cannot resolve before midnight UTC, because the cap does not
  reset before then. Raising the cap mid-day lets probes run again, but the
  alert stays until the day ends.
- An unpriced probe model also stops probing (ADR-0005), and no alert covers
  it yet.
