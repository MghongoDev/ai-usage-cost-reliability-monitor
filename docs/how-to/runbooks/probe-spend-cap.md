# Runbook: The daily probe spend cap stopped probing

Rule: `monitor.probe_spend_cap` in `rules.yaml`. Severity: warning.

## What fired

Today's estimated probe spend for one provider reached
`PROBE_DAILY_CAP_USD`, so the `probe` command skipped that provider's probes
and wrote a `spend_cap` row to `probe_skip` (ADR-0005). The alert names the
provider, the time probing stopped, the spend and the cap.

## Why it matters

While probing is stopped, the monitor measures nothing about that provider's
health. It stores no probe results for the rest of the day, and intervals
with no probe results count as unknown, never as available.

## What to check

1. Read today's skips:
   `SELECT skipped_at, reason, spent_usd, cap_usd FROM probe_skip WHERE skipped_at >= date_trunc('day', now() AT TIME ZONE 'UTC') ORDER BY skipped_at;`
2. Read today's probe results for the provider and look at their token
   counts. A probe should use a few dozen tokens.
3. Check `PROBE_INTERVAL_MINUTES`. A shorter interval sends more probes a day.

## What to do

- If the probes used more tokens than expected, check
  `ANTHROPIC_PROBE_MODEL` or `OPENAI_PROBE_MODEL`. A larger model costs more
  for each token.
- If the interval was shortened on purpose, raise `PROBE_DAILY_CAP_USD` to
  match in a pull request.
- Otherwise, wait. The cap counts spend per UTC day, so probing restarts at
  midnight UTC and the alert resolves on the next evaluation.

## If it fires too often

Raise `PROBE_DAILY_CAP_USD`, or lengthen `PROBE_INTERVAL_MINUTES`. Both are
in the [configuration reference](../../reference/config.md).
