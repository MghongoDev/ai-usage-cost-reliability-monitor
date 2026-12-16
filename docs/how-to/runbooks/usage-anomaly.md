# Runbook: a key's hourly token use is far above its usual level

Rule: `usage.anomaly` in `rules.yaml`. Severity: critical.

## What fired

One key used far more tokens in its last completed hour than it usually does
in that hour of the week. The rule compares the hour with the same hour in
each of the previous four weeks, using the median and the MAD (ADR-0006). The
alert names the provider, the key, the tokens it used, the anomaly score and
the baseline median.

The alert fires after two evaluations in a row find the spike, about 30
minutes after the hour ends. A spike that lasts several hours stays one
alert.

## Why it matters

A runaway loop, a retry storm or a leaked key can spend a month's budget in
hours. Tokens are spent before the cost report shows them.

## What to check

1. Open the dashboard and filter usage to the key. Compare its last few hours
   with the same hours last week.
2. Check which model the tokens went to. A switch to a larger model raises
   cost faster than tokens suggest.
3. Ask the key's owner whether a job, deploy or traffic change explains the
   rise. The key inventory names the owner.
4. If no one expects the traffic, treat the key as leaked.

## What to do

- If the rise is a bug, such as a loop or a retry storm, stop the job that
  uses the key.
- If the key may be leaked, revoke it in the provider console and issue a new
  one to its owner.
- If the rise is expected, such as a launch or a batch job, let the alert
  run. It resolves after four evaluations in a row with no spike, about an
  hour after usage falls.

## If the rule is too noisy or too quiet

An hour with no usage counts as 0 tokens in the baseline, so a usually idle
key alerts on any hour over `min_tokens`. The baseline needs three of the four
previous weeks, so a new key is not scored for its first three weeks. Change `threshold` or `min_tokens` for
the rule in `rules.yaml` in a pull request.
