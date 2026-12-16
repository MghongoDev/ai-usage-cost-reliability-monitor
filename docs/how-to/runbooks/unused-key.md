# Runbook: An active key has had no usage for two weeks

Rule: `governance.unused_key` in `rules.yaml`. Severity: warning.

## What fired

A key that is active in the latest inventory snapshot, and was created more
than `unused_after` (14 days) ago, has had no usage in that time. The alert
names the provider and key, and when the key was last used, or says it was
never used. A key with no status, as OpenAI project keys have, counts as
active (ADR-0007).

## Why it matters

Every live key can leak. A key nobody uses gives no value and keeps that risk
open.

## What to check

1. Find the key in the provider console and note its owner and name.
2. Ask the owner whether any service still needs it, for example a job that
   runs less often than every two weeks.

## What to do

- If no service needs the key, revoke it in the provider console. The alert
  resolves after the next inventory collection no longer lists it as active,
  for two evaluations in a row.
- If a service needs it, leave it. The alert repeats every 7 days until the
  key is used.

## If it fires too often

Raise `params.unused_after` in `rules.yaml` in a pull request. Keep it under
30 days: the database keeps 30 days of usage. The rule stays quiet until the
monitor has stored `unused_after` of usage for the provider.
