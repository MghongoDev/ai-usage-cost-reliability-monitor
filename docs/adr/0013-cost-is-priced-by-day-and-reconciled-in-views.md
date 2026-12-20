# ADR-0013: Cost is priced by day and reconciled in database views

Date: 2026-12-20

Issue: #44

## Context

Providers bill each scope by the day and never say what a key cost. The
monitor has to estimate that from usage, then check the estimate against the
bill. Three things stood in the way:

- The estimate used today's prices for past usage. When two prices overlapped
  it took the higher one. `seed-prices` never ends an old price, so every
  price change overlaps.
- Reconciliation left out unpriced usage, and lost the scope and day of a
  bill with no estimate. Those are the rows most in need of a look.
- The simulator billed a fixed amount, so an estimate could never match a
  bill, whatever the prices.

Grafana runs its own SQL (ADR-0012). Pricing written in Python would have to
be written a second time in the panels.

## Decision

1. **Two views hold the pricing rules.** `daily_cost` prices usage by
   provider, UTC day, scope, key and model. `daily_reconciliation` sets each
   scope's estimate beside its bill. The dashboards read both.
2. **Usage takes the newest price in effect on its own day.** An older price
   needs no end date. `effective_to`, when set, is the first day the price no
   longer applies; after it, an older price with no end date applies again, as
   after a temporary discount. The probe spend cap picks prices the same way.
3. **Unpriced usage stays in view.** A model that lacks any of the four prices
   on the day has no estimate. Reconciliation counts its tokens beside the
   estimate that leaves them out.
4. **The simulator bills the usage it serves, at its own rates.** If it read
   `price_table`, a wrong price would change the bill and the estimate
   together and the error would stay at zero. A bill for today covers the
   hours that have started.
5. **`collect` starts its window at midnight UTC.** A bill covers a whole day, so a day
   whose usage was fetched in part would look under-estimated.
6. **Budgets live in `budgets.yaml`.** An amount applies from its month until
   a later entry for the scope replaces it. `load-budgets` makes the table
   match the file, and `make migrate` runs it.
7. **The budget alert projects billed spend.** The bill is what counts against
   a budget. The rule spreads it over the time the provider's collected bills
   cover. Midnight, a stalled collector or a first run in mid-month then do
   not lower the projection. A projection needs two days of bills, so none is
   made on the 1st and 2nd of a month. A scope already billed more than its
   budget does not wait for them.

## Consequences

- Anthropic's estimate runs about 1% under its bill. One-hour cache writes cost
  twice the input price, and `price_table` has one cache-write price, the
  five-minute one at 1.25 times. Splitting them needs a fifth token class.
- Prices start on 14 October 2026. Earlier usage is unpriced until #46 adds
  prices for the backtest's dates.
- The rates are written down twice, in `price_table` and in the simulator. A
  price change goes in both, or reconciliation shows an error.
- The projection assumes the rest of the month costs what the month so far
  did. A quiet weekend at the start of a month makes it read low.
- The budget table has no provider column, so a scope ID must be unique across
  providers. Usage with no scope, such as Anthropic's default workspace, cannot
  have a budget.
- Changing a view's rules takes a migration.
