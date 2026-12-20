# Rules reference

The `rules` command evaluates the rules listed in `rules.yaml`. ADR-0003
describes the alert lifecycle every rule shares, and the
[guide to adding a rule](../how-to/add-a-new-rule.md) shows how to add one.

## Rules

| Rule id | Type | Severity | Fires when | Runbook |
| --- | --- | --- | --- | --- |
| governance.key_naming | governance_naming | warning | A key in the latest inventory has a name that breaks `pattern`, or no name. | [governance-key-naming.md](../how-to/runbooks/governance-key-naming.md) |
| governance.key_owner | key_owner | warning | A key in the latest inventory has no owner, or a blank one (ADR-0007). | [governance-key-owner.md](../how-to/runbooks/governance-key-owner.md) |
| usage.anomaly | robust_z | critical | A key's tokens in its last completed hour score at least `threshold` against the same hour in the previous weeks (ADR-0006). | [usage-anomaly.md](../how-to/runbooks/usage-anomaly.md) |
| inventory.new_entity | new_entity | warning | A key or model was first seen within `window`, and the provider has older data (ADR-0007). | [new-entity.md](../how-to/runbooks/new-entity.md) |
| inventory.dormant_key | dormant_key | warning | A key used within `window` had no usage for `dormant_after` before that (ADR-0007). | [dormant-key.md](../how-to/runbooks/dormant-key.md) |
| governance.unused_key | unused_key | warning | An active key first seen more than `unused_after` ago has had no usage for that long (ADR-0007). | [unused-key.md](../how-to/runbooks/unused-key.md) |
| budget.projection | budget_projection | warning | A scope's bills for the month, so far or projected to the month's end, come to more than `threshold` times its budget (ADR-0013). | [budget-projection.md](../how-to/runbooks/budget-projection.md) |
| slo.burn | slo_burn | critical | A provider's burn rate is above the limit of the fast or the slow window, with at least `min_failures` failed probes in it (ADR-0014). | [slo-burn.md](../how-to/runbooks/slo-burn.md) |
| monitor.collector_stale | absence | critical | A listed collector source has no successful run within `max_age`, or none at all. Backfill runs never count (ADR-0009). | [collector-stale.md](../how-to/runbooks/collector-stale.md) |
| monitor.probe_spend_cap | probe_cap | warning | The daily probe spend cap stopped a provider's probes since midnight UTC (ADR-0009). | [probe-spend-cap.md](../how-to/runbooks/probe-spend-cap.md) |

## Parameters

### governance_naming

| Param | Default | Meaning |
| --- | --- | --- |
| pattern | `^[a-z0-9_-]+$` | The regular expression a key name must match in full. |

### robust_z

| Param | Default | Meaning |
| --- | --- | --- |
| threshold | 3.5 | The lowest anomaly score that counts as a spike. |
| min_tokens | 1000 | An hour with fewer tokens is not scored. |
| baseline_weeks | 4 | How many earlier weeks give the baseline. An hour with no row counts as 0 tokens once the key has been seen; a key needs at least three baseline points to be scored. |

### key_owner

This rule takes no params.

### new_entity

| Param | Default | Meaning |
| --- | --- | --- |
| window | 24h | How recent a first sighting must be to count as new. |

### dormant_key

| Param | Default | Meaning |
| --- | --- | --- |
| window | 24h | How recent the renewed use must be. |
| dormant_after | 14d | How long a key must go unused to count as dormant. Keep it under the 30-day retention. |

### unused_key

| Param | Default | Meaning |
| --- | --- | --- |
| unused_after | 14d | How long an active key may go unused. Keep it under the 30-day retention. |

### budget_projection

| Param | Default | Meaning |
| --- | --- | --- |
| threshold | 1.0 | The share of the budget that billed or projected spend must pass. |
| min_days | 2 | How many days of this month's bills a projection needs. Spend already past the budget does not wait. Days before the provider's first collected bill do not count. |

Budgets are in `budgets.yaml`. A scope with no budget is not checked.

### slo_burn

| Param | Default | Meaning |
| --- | --- | --- |
| fast_window | 1h | The window that catches an outage. |
| fast_burn | 14.4 | The burn rate the fast window must pass. |
| slow_window | 24h | The window that catches repeated failures. |
| slow_burn | 3 | The burn rate the slow window must pass. |
| min_failures | 2 | How many failed probes a window must hold. |

The 99% target is set in the `provider_health` database function.

### absence

| Param | Default | Meaning |
| --- | --- | --- |
| sources | (none) | The collector sources to check, each matched by its exact name, such as `anthropic.usage`. |
| max_age | 1h | How old a source's last successful run may be. |

### probe_cap

This rule takes no params.

## Lifecycle settings

Every rule sets these. Counts are evaluations; the deployed cycle evaluates
every 15 minutes.

| Field | Meaning |
| --- | --- |
| for_evaluations | Evaluations in a row the condition must hold before the alert fires. |
| resolve_after | Evaluations in a row the condition must be clear before the alert resolves. |
| cooldown | The shortest time between an alert's last notice and a new fire notice for it (ADR-0003). |
| reminder_interval | How often a firing alert sends a reminder. Optional. |
