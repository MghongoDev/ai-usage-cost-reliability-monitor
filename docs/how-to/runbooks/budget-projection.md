# Runbook: A scope has passed its budget or is on course to

Rule: `budget.projection` in `rules.yaml`. Severity: warning.

## What fired

A scope (workspace or project) has already been billed more than its monthly
budget, or will be if it keeps spending at this month's rate. The alert says
which, and names the scope, the amount and the budget.

A projection needs two days of bills, so on the 1st and 2nd of a month the
rule reports only scopes already past their budget. Budgets are in
`budgets.yaml`.

## Why it matters

The month is not over, so there is still time to slow the spend or agree a
larger budget.

## What to check

1. Open the Cost dashboard in Grafana, set the time range to this month, and
   find the scope in "Reconciliation by scope and day". See whether its bill
   rose on one day or grew all month.
2. Find the keys with the highest estimated cost in the scope:
   `SELECT api_key_id, sum(estimated_usd) FROM daily_cost WHERE scope_id = '<scope>' AND day >= date_trunc('month', now() AT TIME ZONE 'UTC') GROUP BY api_key_id ORDER BY 2 DESC NULLS LAST;`
3. Read the scope's bills for the month:
   `SELECT day, sum(amount_usd) FROM cost_fact WHERE scope_id = '<scope>' AND day >= date_trunc('month', now() AT TIME ZONE 'UTC') GROUP BY day ORDER BY day;`
4. Check whether `usage.anomaly` is firing for one of the scope's keys. A
   runaway loop can set off both alerts.

## What to do

- If one key is running away, follow the
  [usage anomaly runbook](usage-anomaly.md).
- If the growth is expected, agree a new amount with the scope's owner. Add
  an entry for the scope to `budgets.yaml` from this month in a pull request,
  then run `monitor load-budgets`.
- If the alert is a projection and one costly day early in the month caused
  it, wait. Each normal day lowers the projection, and the alert resolves once
  it is back under the budget.

## If it fires too often

Raise `params.threshold` for the rule in `rules.yaml` in a pull request: `1.1`
fires at 110% of the budget. Raise `params.min_days` if it fires only in the
first days of a month.
