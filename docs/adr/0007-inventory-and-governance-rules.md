# ADR-0007: Inventory and governance rules

Date: 2026-12-17

Issue: #41

## Context

Ticket #41 asks for alerts on changes to the key inventory: a new key or
model, a dormant key used again, a key unused for N days, and a key that
breaks the naming or owner convention. A new key or model must be judged
against all stored history, not only the last hour.

Four facts about the data shape these rules. The database keeps 30 days
(ADR-0001), so usage older than that is gone. The first collection on an
empty database sees every key at once. A backfill writes usage but no
inventory, so the first fetch after it lists keys the monitor never saw,
some of them months old. And the inventory upsert sets `fetched_at` again on
each fetch within a day, so a key's first fetch time moves forward until its
first day ends.

## Decision

1. **A key is seen at the earliest of its provider creation time, its first
   inventory fetch and its first hourly usage row.** A model is seen at its
   first hourly usage row. Daily rows do not count, because they start at
   00:00. A provider is watched from its first stored inventory fetch or
   hourly usage row; a creation time does not count, because the monitor
   did not store it then. On the simulator, without creation time, the first fetch after a
   29-day backfill called four keys created on 2026-09-01 new.
2. **New entity.** A key or model is new when it was first seen within the
   last `window` (24 hours), and the provider was watched from before the
   window. The subject is `key:provider:id` or `model:provider:name`.
3. **Dormant key.** A key is dormant when its earliest hourly usage in the
   last `window` follows at least `dormant_after` (14 days) with no usage,
   and the key was seen before that stretch began. A key never used counts
   as unused from its first sighting. The provider must have been watched,
   through inventory fetches or usage rows, since the stretch began.
4. **Unused key.** An active key in the latest inventory snapshot, first
   seen more than `unused_after` (14 days) ago, with no hourly usage in that
   time. A key with no status counts as active, because OpenAI project keys
   carry none. The provider must have been watched for `unused_after`.
5. **Key owner.** A key in the latest snapshot whose owner is missing or
   blank. It is a separate rule from key naming, with its own runbook.
6. **Fire at once for new and dormant keys.** Both conditions hold for the
   whole `window`, so `for_evaluations` is 1 and the 24-hour reminder never
   comes due before the alert resolves.

## Consequences

- An empty database raises no new entity alerts on its first day, except
  for keys the provider created within the window. A fresh monitor reports
  no unused or dormant key until it has watched the provider for 14 days.
- Fourteen days leaves room inside the 30-day retention. With 30, the usage
  before a long quiet stretch would already be deleted, and a dormant key
  would look new instead.
- A key used on a schedule longer than 14 days apart fires the dormant key
  rule every time it runs. Its runbook says how to raise `dormant_after`.
- A key known only from the inventory stays new for up to a day longer than
  `window`, because `fetched_at` moves forward during its first day. The
  alert fires on time; it only resolves later.
- A key used without being listed, for example on a provider whose
  inventory the monitor cannot read, is still seen through its usage rows.
- The old `new_entity_rule` and `absence_rule` functions are deleted. Stale
  collector alerts belong to #42.
