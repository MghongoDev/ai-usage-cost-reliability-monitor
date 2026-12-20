# Runbook: A key or model was seen for the first time

Rule: `inventory.new_entity` in `rules.yaml`. Severity: warning.

## What fired

A key or model appeared that the monitor had never seen before. The alert
names the provider and the key or model, and the time it was first seen. A
key is seen when the provider created it, when the key inventory first lists
it, or when a usage row first carries it, whichever is earliest; a model is
seen when a usage row first carries it. The check covers all stored
history, not only the last hour (ADR-0007).

## Why it matters

A key nobody expected may be a leak, or a team working around review. A new
model can change the price per token several times over.

## What to check

1. Open the provider console and find the key or model.
2. For a key: check its name, owner and creation time, and ask the owner what
   it is for.
3. For a model: check which keys use it on the dashboard, and look up its
   price in `price_table`.

## What to do

- If the key is expected, leave it. The alert resolves on its own once the key
  has been known for `window` (24 hours).
- If the key is not expected, revoke it in the provider console.
- If a new model is expected but has no price, add it to `seed_price_table`
  in `src/monitor/collectors/cost.py`, starting no later than the day the model
  was first used, and run `monitor seed-prices`, so cost estimates include it.

## If it fires too often

Shorten `params.window` in `rules.yaml` in a pull request. The rule does not
fire on an empty database: the provider must have data from before the
window.
