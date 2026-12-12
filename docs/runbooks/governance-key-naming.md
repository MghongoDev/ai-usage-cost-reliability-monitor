# Runbook: API key name breaks the naming convention

Rule: `governance.key_naming` in `rules.yaml`. Severity: warning.

## What fired

A key in the latest inventory snapshot has a name that does not match the
naming pattern (by default `^[a-z0-9_-]+$`: lowercase letters, digits,
hyphens and underscores), or has no name. The alert names the provider,
workspace or project, and key.

## Why it matters

Key names let an operator trace spend and anomalies back to a team or
service.
A key named `test` or `Prod Key!` makes that harder.

## What to check

1. Open the provider console and find the key by its ID.
2. Ask the key's owner, or the workspace or project owner, what the key is
   for.
3. Check whether the key is still in use: the dashboard shows usage per key.

## What to do

- If the key is in use, rename it to follow the convention, for example
  `<team>-<service>-<env>`.
- If it is not in use, revoke it.

The alert resolves after the next inventory collection shows the new name, or
no longer lists the key, for two evaluations in a row.

## If the convention itself is wrong

Change `params.pattern` for the rule in `rules.yaml` in a pull request.
