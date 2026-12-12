# ADR-0003: Alert lifecycle with rules in YAML, state in alert_event, and notices sent after commit

Date: 2026-12-12

Issue: #39

## Context

Spec #1 asks for an alert lifecycle with a fingerprint per rule and subject,
`for_evaluations` before firing, a cooldown, reminders at an interval, a
resolve notice once the condition has cleared for several evaluations, and
state that survives a restart without resending. The first version raised a
KeyError on the second evaluation of any alert, resolved alerts after a fixed
number of evaluations whether or not the condition had cleared, hardcoded the
rule list in the CLI and never sent a notice.

The spec names these settings but does not define the cooldown, how a rule
says its condition has cleared, or when a notice is sent relative to the
database write.

## Decision

1. **Rules are listed in `rules.yaml`.** Each entry names a rule type from the
   registry, its parameters, severity, summary, runbook and lifecycle policy.
   A malformed file stops the `rules` command with an error that names the
   rule and the field. Only listed rules run.
2. **A rule returns findings, not alert rows.** A finding is one subject whose
   condition holds now. Its fingerprint is the rule id plus the subject. Every
   pending or firing alert of the same rule with no finding in this
   evaluation counts as a false evaluation. Alerts resolve because the
   condition cleared.
3. **The lifecycle is one pure function**, `step(state, condition, now,
   policy)`, which returns the new state and at most one notice:
   - `pending` until the condition holds for `for_evaluations` evaluations in
     a row, then `firing` with a fire notice;
   - a reminder every `reminder_interval` after the last notice while firing;
   - `resolved` with a resolve notice after `resolve_after` false evaluations
     in a row;
   - a pending alert whose condition clears never notifies.
4. **The cooldown is the minimum time between the last notice and a new fire
   notice for the same fingerprint.** An alert that resolves and fires again
   within the cooldown fires at once but sends its fire notice on the first
   evaluation after the cooldown ends. If it clears before then, it resolves
   without a notice, since the operator never heard it came back.
   Counts are in evaluations; the cooldown and the reminder interval are
   durations.
5. **The command sends notices after the transaction commits.** Each rule
   runs in its own savepoint, so one failing rule does not stop the others.
   The command then exits 1, so the scheduled cycle reports the failure. The
   old `--window-hours` option is gone: each rule decides what history it
   reads.
6. **One row per fingerprint.** A resolved alert that fires again reuses its
   row: `first_fired_at` moves to the new episode and `fire_count` goes up.

## Consequences

- A restart, or any second run, never resends a notice for saved state.
- A crash between the commit and the send loses that one notice. We accept
  at-most-once delivery: a reminder follows a lost notice, while a resent
  notice is spam, which the spec rules out.
- Each new episode of an alert overwrites the last. Alert history, if
  needed, belongs in a separate table.
- `first_fired_at` holds the first true evaluation of the episode, set while
  the alert is still pending. Notices report it as "since".
- The rules that were not on this lifecycle (usage anomaly, new entity,
  absence, budget projection, SLO burn) stop running until their tickets
  (#40, #41, #42, #44, #45) add them to `rules.yaml` with a runbook. Until
  then the cycle raises only governance naming alerts.
