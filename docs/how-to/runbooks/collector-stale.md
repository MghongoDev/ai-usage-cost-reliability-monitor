# Runbook: A collector source has had no successful run for over an hour

Rule: `monitor.collector_stale` in `rules.yaml`. Severity: critical.

## What fired

One collector source, such as `anthropic.usage` or `openai.cost`, has no
successful run in `collector_run` within `max_age` (1 hour). The alert names
the source and the time of its last successful run, or says it never had one.
Each source is checked on its own, so a fresh cost run does not hide a stalled
usage collector. Backfill runs do not count (ADR-0009).

## Why it matters

The dashboards and the other rules read what the collectors store. When a
collector stops, the panels go quiet and the spend and usage rules stop
seeing new data. Without this alert, a broken collector looks like a quiet
day.

## What to check

1. Read the source's recent runs:
   `SELECT started_at, success, error FROM collector_run WHERE source = '<source>' ORDER BY started_at DESC LIMIT 5;`
2. If the rows show `success = false`, read `error`. A missing required field
   names the field; an HTTP error names the status.
3. If there are no recent rows at all, check that the scheduled pipeline ran:
   open the repository's Actions tab and read the latest `Pipeline` run.

## What to do

- A 401 or 403: the admin key was revoked or rotated. Set the new key in the
  repository secrets.
- A missing required field: the provider changed its response shape. Read the
  last stored page in `raw_payload` for that endpoint and update the typed
  model in `src/monitor/collectors/models.py`.
- The pipeline did not run: GitHub may have disabled the schedule after 60
  idle days (ADR-0001). Re-enable it in the Actions tab.

The alert resolves after the source has a successful run within `max_age`
for two evaluations in a row.

## If it fires too often

Raise `params.max_age` in `rules.yaml` in a pull request. GitHub's scheduler
often starts runs late, so keep `max_age` at several cycles.
