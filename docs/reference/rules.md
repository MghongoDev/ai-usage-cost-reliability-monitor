# Rules reference

The `rules` command evaluates the rules listed in `rules.yaml`. ADR-0003
describes the alert lifecycle every rule shares, and the
[guide to adding a rule](../how-to/add-a-new-rule.md) shows how to add one.

## Rules

| Rule id | Type | Severity | Fires when | Runbook |
| --- | --- | --- | --- | --- |
| governance.key_naming | governance_naming | warning | A key in the latest inventory has a name that breaks `pattern`, or no name. | [governance-key-naming.md](../how-to/runbooks/governance-key-naming.md) |
| usage.anomaly | robust_z | critical | A key's tokens in its last completed hour score at least `threshold` against the same hour in the previous weeks (ADR-0006). | [usage-anomaly.md](../how-to/runbooks/usage-anomaly.md) |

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

## Lifecycle settings

Every rule sets these. Counts are evaluations; the deployed cycle evaluates
every 15 minutes.

| Field | Meaning |
| --- | --- |
| for_evaluations | Evaluations in a row the condition must hold before the alert fires. |
| resolve_after | Evaluations in a row the condition must be clear before the alert resolves. |
| cooldown | The shortest time between an alert's last notice and a new fire notice for it (ADR-0003). |
| reminder_interval | How often a firing alert sends a reminder. Optional. |
