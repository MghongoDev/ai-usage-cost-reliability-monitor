# Runbook: A provider is failing probes faster than its SLO allows

Rule: `slo.burn` in `rules.yaml`. Severity: critical.

## What fired

Anthropic or OpenAI failed too many of the monitor's own probes. The SLO is 99%
availability, so 1% of probes may fail. The alert gives the burn rate, which is
how many times faster than that the provider is failing, and the window it was
measured over:

- 1 hour above 14.4: an outage now.
- 24 hours above 3: repeated failures through the day, or an outage that has
  ended.

At least two probes must fail. Only `server_error`, `overloaded`, `timeout` and
`network` outcomes count
([ADR-0014](../../adr/0014-provider-health-comes-from-probes.md)).

## Why it matters

Your applications call the same API, so their requests are probably failing too.
The usage and cost reports do not show errors.

## What to check

1. Open the Reliability dashboard in Grafana. "Fast burn rate" shows whether the
   failures are still going on, and "Error mix" shows what kind they are.
2. Read the provider's latest probes:
   `SELECT probed_at, outcome, status_code, latency_ms FROM probe_result WHERE provider = '<provider>' ORDER BY probed_at DESC LIMIT 10;`
3. Open the provider's status page: <https://status.claude.com> or
   <https://status.openai.com>.
4. If both providers fired at once with `network` or `timeout`, suspect the
   monitor's own network first.

## What to do

- If the provider reports an incident, tell the teams that use it and move
  urgent work to the other provider.
- If the status page shows nothing, send one request with your own key. If it
  fails too, report it to the provider with the times from step 2.
- If only the 24-hour window is burning and recent probes are `ok`, the outage
  is over. Wait for the alert to resolve.

The alert resolves after two evaluations in a row with both windows under their
limits. That can take a day after a long outage. It also resolves if probes
stop, because old failures leave the windows, so check "Unknown" on the
dashboard before you call the provider healthy.

## If it fires too often

Raise `fast_burn`, `slow_burn` or `min_failures` under the rule's `params` in
`rules.yaml`, in a pull request.
