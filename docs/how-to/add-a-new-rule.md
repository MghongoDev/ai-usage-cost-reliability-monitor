# Add a rule

Rules are the conditions the monitor evaluates to raise alerts. This guide
shows how to add one. The design is in ADR-0003.

## How a rule runs

The `rules` command reads `rules.yaml`, runs each listed rule, and hands the
rule's findings to the engine. The engine owns the alert lifecycle:
fingerprints, pending to firing, cooldown, reminders and resolve notices.
The engine stores state in `alert_event` and sends notices to the console,
or to Slack when `SLACK_WEBHOOK_URL` is set.

A rule only decides which subjects match its condition right now. It never
writes alert rows or sends anything.

## The rule contract

A rule type is a function `(conn, params, now) -> list[Finding]`:

- `conn` is the database connection, `params` the rule's `params` from
  `rules.yaml`, and `now` the evaluation time.
- It returns one `Finding` per subject whose condition holds now, and an
  empty list when none does. A subject with no finding counts as clear,
  which is how its alert resolves.

A `Finding` has these fields:

| Field | Purpose |
| --- | --- |
| subject | What the rule watched, unique within the rule, such as `anthropic:apikey_01`. The fingerprint is the rule id plus this. |
| detail | What happened, in one sentence. |
| provider, scope_id, api_key_id | Where. Leave a field as `None` when it does not apply. |
| amount | How much, such as `1 key` or `$950 of $1,000`. |

## Add the rule

1. Write the function in a module under `src/monitor/rules/` that holds the
   rules reading the same data, such as `governance.py` for rules on the
   latest key inventory snapshot. Start a new module when no existing one
   fits. Cite the rule's issue in the module docstring.
2. Register it under a type name in `RULE_TYPES` in
   `src/monitor/rules/registry.py`.
3. Write its runbook in `docs/how-to/runbooks/`: what fired, why it matters, what to
   check and what to do.
4. List it in `rules.yaml`:

   ```yaml
   - id: usage.anomaly
     type: robust_z
     severity: critical
     summary: A key's hourly token use is far above its usual level for that hour
     params:
       threshold: 3.5
       min_tokens: 1000
       baseline_weeks: 4
     for_evaluations: 2
     resolve_after: 4
     cooldown: 1h
     reminder_interval: 4h
     runbook: usage-anomaly.md
   ```

   `for_evaluations` and `resolve_after` count evaluations, and the deployed
   cycle evaluates every 15 minutes. `cooldown` and `reminder_interval` are
   durations such as `30m`, `4h` or `7d`. `reminder_interval` is optional.
5. Add unit tests that feed known database state to the function and check
   the findings it returns.

## Verify

```bash
uv run monitor rules
curl "http://127.0.0.1:8002/alerts?state=firing"
```

`monitor rules` prints each notice it sends and ends with
`[rules] evaluated N of N rules`. It exits 1 if any rule failed, and names
the rule.

## Related

- ADR-0003 records the lifecycle rules.
- [Rules reference](../reference/rules.md) lists the rules in `rules.yaml`.
- `tests/test_alert_engine.py` runs a rule end to end through the CLI.
