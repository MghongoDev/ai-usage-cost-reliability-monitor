# ADR-0014: Provider health comes from probes, and the burn alert has two windows

Date: 2026-12-20

Issue: #45

## Context

Spec #1 asks for availability over 1 hour, 24 hours and 30 days, latency
percentiles, the error mix, and an alert on error-budget burn over a fast and a
slow window. It says an interval with no probe data is unknown, never available.
It does not set a target or say which failures are the provider's fault.

The first version had a `sloe_metric` table that no command wrote to. It counted
every outcome other than `ok` as down, so an expired probe key would have looked
like a provider outage.

## Decision

1. **One database function measures health.** `provider_health(as_of, lookback)`
   reads `probe_result` and returns a row per provider. The burn rule, the
   Reliability dashboard and `/slo` all call it, so they cannot disagree. It
   takes the time as an argument (ADR-0011). Nothing is stored, and
   `sloe_metric` is dropped.
2. **Down means the provider failed.** `server_error`, `overloaded`, `timeout`
   and `network` count as down. `rate_limited`, `auth_error` and `bad_request`
   are faults in our key, quota or request. They count as unknown and still
   appear in the error mix.
3. **Availability is answered probes over answered and failed probes.** An hour
   with neither is unknown. The function reports the share of unknown hours
   beside the availability, and returns no availability when every hour is
   unknown. The unit is an hour because GitHub often starts cycles late, and a
   15-minute unit would show gaps that only mean a late start.
4. **The target is 99%, so the error budget is 1%.** Burn rate is the error
   rate divided by the budget. At a burn rate of 1 the provider fails exactly
   the 1% it is allowed.
5. **`slo_burn` fires when either window burns too fast.** The limits are 14.4
   over 1 hour, which spends 2% of a 30-day budget, and 3 over 24 hours, which
   spends 10%. The window must also hold two failed probes. One failure in an
   hour of four probes is a burn rate of 25, so a single lost request would
   fire the alert without that rule. Each provider has one alert, which names
   the windows that are burning.
6. **Latency counts answered probes only.** A timeout measures our 30-second
   limit, not the provider.

## Consequences

- The alert fires on the second failed probe, 15 to 30 minutes into an outage.
- After a long outage the 24-hour window can keep the alert open for up to a day
  after the provider recovers.
- With a full day of 96 probes, the slow window fires on the third failure, so
  it cannot see an error rate below about 3%. With fewer usable probes it can
  fire on the second.
- A network fault on the monitor's side counts as the provider being down,
  because a probe cannot tell the two apart. Both providers alerting at once
  points to the monitor's network.
- If probes stop while the alert is firing, its failures age out of both windows
  and it resolves without proof that the provider recovered. The dashboard shows
  those hours as unknown. The probe spend cap alert covers one cause (ADR-0009);
  a rejected probe key has no alert.
- Changing the target needs a migration. The limits and windows are in
  `rules.yaml`.
- The scheduled GitHub run starts with an empty database until #49, so its
  longer windows are mostly unknown.
