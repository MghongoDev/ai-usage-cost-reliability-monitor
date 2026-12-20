# Monitoring cost

The monitor estimates cost from usage, not from the billing APIs alone.
Usage reports give token counts; cost reports give billed USD. The
difference is per-key attribution, which the system estimates, and
reconciliation, which the system measures.

## How cost is estimated

The collector stores usage in `usage_fact` with token counts broken into
token classes: uncached input, cached input, cache creation, and output.
`price_table` stores the price per million tokens for each model and class.
The estimated cost of a row is:

```
input_uncached * price_input_uncached / 1000000
+ input_cached * price_input_cached / 1000000
+ cache_creation * price_cache_creation / 1000000
+ output_tokens * price_output / 1000000
```

The price is the newest one in effect on the UTC day of the usage, so a price
change does not alter the cost of earlier days. If a model lacks a price for
any class on that day, the usage is `unpriced`, never zero. The `daily_cost`
view holds the result by day, scope, key and model
([ADR-0013](../adr/0013-cost-is-priced-by-day-and-reconciled-in-views.md)).

To record a price change, add rows to `seed_price_table` in
`src/monitor/collectors/cost.py` with the date the new price starts, and run
`monitor seed-prices`. Leave the old rows in place: they price the usage from
before that date.

## Reconciliation

The `daily_reconciliation` view has a row for each scope and day: the
estimate, the bill in `cost_fact`, the difference as a percentage of the bill,
and the tokens the estimate leaves out because they are unpriced. The Cost
dashboard shows it.

| What you see | Likely cause |
| --- | --- |
| About 1% on Anthropic, none on OpenAI | Expected. `price_table` has no separate rate for one-hour cache writes. |
| Unpriced tokens above zero | A model has no price for that day. Add one. |
| A large error on every day | A price is wrong. Check `price_table` against the provider's price page. |
| A large error on one day | Usage for that day is missing. Look for failed runs in `collector_run`. |
| A bill with no estimate | None of that scope's usage was collected or priced. |

## What the billing APIs do not report

- Token counts per key. The usage endpoint reports per-key tokens; the
  cost endpoint reports org-level dollars. Per-key cost is estimated, then
  reconciled against the cost total.
- Availability and latency. The billing APIs do not probe the service. The
  simulator and the collector's probe job fill this gap.
- Per-key availability where keys are not attributable. Console usage has
  no key and counts as unknown.

## Data freshness

Usage and cost data appears within a few minutes of the API call
completing. The scheduler re-pulls the trailing window on every cycle, so
the dashboards are always a few minutes behind the providers.
