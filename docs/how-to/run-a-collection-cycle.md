# Run a collection cycle

A cycle is one pass of collect, probe, rule evaluation, and raw payload
pruning. This guide shows the commands and the state they produce.

## Why four steps

The system is split into independent jobs. Collect fetches the data, probe
measures the live service, rules compare the data against conditions, and
prune-raw deletes raw payloads past their retention period. Splitting them
lets the scheduler run each at its own cadence and keeps a single failure
from stopping the others.

## Run all four steps

```bash
make cycle
```

`make cycle` runs `collect`, `probe`, `rules` and `prune-raw` in that order.

On a fresh clone, run `make demo` instead. It also starts the services and
creates the database ([Quick start](../tutorials/quickstart.md)).

## What each step does

### collect

```bash
uv run monitor collect --provider all --days 1
```

Fetches today's and yesterday's (UTC) usage, cost and key inventory from the
configured providers. With the simulator the data is the same every time, because the
seed is fixed.

If a provider answers 429 or 5xx, collect retries up to five attempts. Any
other 4xx, a network error, or a Retry-After over 60 seconds stops the run at
once, and `collector_run.error` holds the error message. A response missing a
required field, such as a cost result with no amount, also stops the run, and
the error names the field. The cycle's data rolls back, but the failed
`collector_run` row stays (ADR-0008). The next cycle re-pulls the same window.

To check for schema drift, read `collector_run.unknown_fields`. Each usage
fetch and each cost fetch writes its own row, with `source` set to
`<provider>.usage` or `<provider>.cost`. ADR-0004 explains the retry and
chunking rules.

### probe

```bash
uv run monitor probe
```

Sends one canary request per provider with its probe key and stores the
outcome, latency, status code and tokens in `probe_result`. A probe failure is
stored, not raised.

A provider probed less than 10 minutes ago is not due (`PROBE_INTERVAL_MINUTES`
less 5 minutes); `probe` prints `not due` and sends nothing. When today's probe spend has reached
`PROBE_DAILY_CAP_USD`, or the probe model has no price, `probe` prints
`skipped` and writes a `probe_skip` row instead. See ADR-0005.

### rules

```bash
uv run monitor rules
```

Evaluates the rules listed in `rules.yaml` and stores each alert's state in
`alert_event`. It prints a notice when an alert fires, sends a reminder or
resolves, and stays silent otherwise. See ADR-0003.

### prune-raw

```bash
uv run monitor prune-raw
```

Deletes raw payloads older than `RAW_PAYLOAD_RETENTION_DAYS` (14 by default)
and prints how many it deleted. See ADR-0004.

## Check the cycle worked

```bash
make check-cycle
```

This exits 1 unless each provider has usage, cost and a successful probe from
the last hour. CI runs it after every cycle (ADR-0015).

## What changes in the database

- `usage_fact` gains new buckets.
- `collector_run` gains a `<provider>.usage` and a `<provider>.cost` row per
  provider, each with its unknown field count. A failed fetch keeps its row.
- `raw_payload` gains a row per page fetched and loses rows past retention.
- `probe_result` gains a row per provider that was due a probe.
- `probe_skip` gains a row per probe the spend cap stopped.
- `alert_event` gains or updates a row for each alert a rule raises.

## Read it back

```bash
curl "http://127.0.0.1:8002/usage?limit=5"
curl "http://127.0.0.1:8002/cost?limit=5"
curl http://127.0.0.1:8002/probes
curl "http://127.0.0.1:8002/alerts?state=firing"
```

## Next steps

- [Debug a probe](debug-a-probe.md) if a probe fails or reports a bad
  outcome.
- [Add a rule](add-a-new-rule.md) to change what the rule engine evaluates.
- See the control-plane reference for the HTTP endpoints.
