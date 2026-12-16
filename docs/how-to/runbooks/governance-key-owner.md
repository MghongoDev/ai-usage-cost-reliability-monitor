# Runbook: An API key has no owner

Rule: `governance.key_owner` in `rules.yaml`. Severity: warning.

## What fired

A key in the latest inventory snapshot has no owner, or a blank one. The
owner is the Anthropic key's `created_by` user, or the OpenAI key's `owner`
user or service account. The alert names the provider, workspace or project,
and key (ADR-0007).

## Why it matters

When a key leaks, spikes or sits unused, the operator needs someone to ask.
A key with no owner leaves nobody to answer for it.

## What to check

1. Find the key in the provider console.
2. Check who created it in the console's audit log, if the provider keeps one.
3. Ask the workspace or project owner which service uses it.

## What to do

- If a team still needs the key, replace it with one created by a named user
  or service account on that team, then revoke the old key.
- If nobody needs it, revoke it.

The alert resolves after the next inventory collection shows an owner, or no
longer lists the key, for two evaluations in a row.
