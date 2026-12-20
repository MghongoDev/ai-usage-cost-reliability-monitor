# First collection cycle

Run collect, probe and rules one at a time, and read the rows they write. Start
the services and create the database first:

```bash
make up
make migrate
```

If you ran `make demo`, both are done, and it ran one cycle already.

## 1. Collect

```bash
make collect
```

`monitor collect` fetches usage, cost and inventory for today and the two
days before it (UTC) from both providers and stores them. Running it again
updates the same rows, so nothing is counted twice.

## 2. Probe

```bash
make probe
```

`monitor probe` sends one canary request to each provider and stores the
outcome, latency, and status code in `probe_result`. Run it again within ten
minutes and it prints `not due`, because each provider is probed once every 15
minutes.

## 3. Evaluate rules

```bash
make rules
```

`monitor rules` evaluates the rules in `rules.yaml` and stores each alert's
state. It ends with `[rules] evaluated 10 of 10 rules`.

The naming rule needs to see a problem twice, so run `make rules` again if you
have not run a cycle before. You get one notice for each of the 12 simulator
keys, because names like `Key 1` have a capital letter and a space:

```text
[alert] FIRING: API key name breaks the naming convention
  what: Key apikey_01 has name 'Key 1', which does not match ^[a-z0-9_-]+$
```

The next run does not repeat them. The alerts are still firing, and the monitor
stays quiet until the next reminder. You may see other alerts too, depending on
the time of day.

## 4. Read the control plane

Run `make run` in a second terminal. It serves on `127.0.0.1:8002`. Then fetch
the datasets:

```bash
curl "http://127.0.0.1:8002/usage?limit=3"
curl "http://127.0.0.1:8002/cost?limit=3"
curl http://127.0.0.1:8002/probes
curl "http://127.0.0.1:8002/alerts?state=firing"
curl http://127.0.0.1:8002/metrics
```

Each dataset endpoint returns `{"dataset": "usage", "rows": [...]}`.
`/metrics` returns Prometheus text.

## What you should see

- `/usage` rows carry `provider`, `bucket_start`, `bucket_width`, and the
  token columns (`requests`, `input_uncached`, `input_cached`,
  `cache_creation`, `output_tokens`).
- `/cost` rows carry `provider`, `day`, and `amount_usd`.
- `/probes` rows carry `provider`, `probed_at`, `outcome`, and
  `latency_ms`.
- `/alerts?state=firing` returns at least the 12 naming alerts.
- `/metrics` returns `# TYPE monitor_usage_rows counter` families.

## Troubleshooting

If `/health` returns 503, the database is not reachable. Check that
`make up` finished and that `DATABASE_URL` points at port 55434.

If `/usage` is empty, run `make collect`. If that fails to connect, run
`docker compose ps` and check that the simulator is `healthy`.
