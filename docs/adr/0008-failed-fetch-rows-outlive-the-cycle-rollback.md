# ADR-0008: A failed fetch's collector_run row outlives the cycle's rollback

Date: 2026-12-18

Issue: #54

## Context

`monitor collect` runs one database transaction for the whole cycle: usage,
cost and key inventory for each provider. When a fetch raises, the runner
writes a failed `collector_run` row and re-raises, and the transaction rolls
back. The failed row rolled back with it, so a fetch that failed left no
trace in the database. No test caught this, because no test read the table
after a failed `collect`.

Ticket #54 asks that a failed cost fetch still writes its row. The staleness
rule in #42 reads `collector_run`, and needs to see failed runs as well as
successful ones.

There were two ways to keep the row:

- Commit each fetch on its own, so a failed cost fetch keeps the usage rows
  written before it.
- Keep one transaction for the cycle's data, and write only the failed row
  on a separate connection.

## Decision

The cycle's data stays all-or-nothing. When a fetch fails, the runner writes
its `collector_run` row on a separate connection from the same engine and
commits it there, then re-raises. The cycle's transaction rolls back as
before. This applies to usage fetches and cost fetches alike.

## Consequences

- A failed fetch is always on record, with its source, window and error,
  even though the cycle keeps none of its data.
- A cycle never leaves half its data behind, so reconciliation never
  compares a day's usage against a cost fetch that did not run.
- A failure costs the whole cycle's data. The next cycle re-pulls the same
  trailing window, so the loss is one cycle's delay.
- A failed fetch's raw pages roll back with the cycle, so the response that
  failed to parse is not kept in `raw_payload`. The `collector_run.error`
  names the field that failed. To see the full response, fetch the same
  window again by hand.
- The runner opens a second connection only on failure. On the free Postgres
  (ADR-0001) that is one extra connection for a moment.
- The separate connection cannot see rows the failed cycle wrote, and it
  writes nothing those rows depend on, so the two cannot conflict.
