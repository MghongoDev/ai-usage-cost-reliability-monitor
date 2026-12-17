# Runbook: A key with no usage for two weeks was used again

Rule: `inventory.dormant_key` in `rules.yaml`. Severity: warning.

## What fired

A key that had no usage for at least `dormant_after` (14 days) was used in the
last `window` (24 hours). The alert names the provider and key, when it was
used, and when it was last used before that. A key that was listed in the
inventory but never used counts as unused from when it was first listed
(ADR-0007).

## Why it matters

A key that sat unused and then wakes up may have leaked, or may belong to a
service that was meant to be retired.

## What to check

1. Find the key in the provider console and note its owner and name.
2. On the dashboard, look at the key's usage since it woke: which models, how
   many tokens, and from which workspace or project.
3. Ask the owner whether the use was planned, such as a monthly batch job.

## What to do

- If the use was planned, leave it. The alert resolves once the hour the key
  woke is more than `window` ago.
- If it was not planned, revoke the key in the provider console and replace
  it for any service that still needs one.

## If it fires too often

A key used on a fixed schedule longer than 14 days apart fires every time.
Raise `params.dormant_after` in `rules.yaml` in a pull request. Keep it under
30 days: the database keeps 30 days of data, so a longer quiet stretch cannot
be seen.
