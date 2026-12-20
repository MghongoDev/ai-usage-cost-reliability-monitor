# Quick start

Start the whole system from a fresh clone and look at its data. You need no
vendor keys: the bundled simulator stands in for Anthropic and OpenAI. The
first run takes a few minutes, mostly to download images.

## Prerequisites

- [uv](https://github.com/astral-sh/uv), on your `PATH`.
- Docker with Docker Compose, and `make`.
- Four free ports: 55434, 8001, 8002 and 3000.

## Step 1: Clone

```bash
git clone https://github.com/MghongoDev/ai-usage-cost-reliability-monitor
cd ai-usage-cost-reliability-monitor
```

## Step 2: Run the demo

```bash
make demo
```

This starts the services, creates the database, collects a week of data,
probes each provider once and evaluates the rules. It ends with:

```text
The demo is ready.
  Grafana:        http://localhost:3000/d/overview
  Simulator:      http://localhost:8001/docs
  Postgres:       localhost:55434
  Control plane:  http://127.0.0.1:8002/docs, once you run 'make run'
Run 'make down' to stop.
```

## Step 3: Look at the dashboards

Open <http://localhost:3000/d/overview> for spend and tokens. Links at the top
lead to the Cost and Reliability dashboards.

Reliability shows one probe for each provider, and most of the past as unknown.
Its burn rate charts need a second probe, 15 minutes later, to draw a line.

## Step 4: Run the control plane

```bash
make run
```

This serves the same data over HTTP on port 8002 until you press Ctrl+C. In a
second terminal:

```bash
curl http://127.0.0.1:8002/health
```

It answers `{"status":"ok","database":"reachable"}`. The
[HTTP API reference](../reference/api-http.md) lists the other endpoints.

## Step 5: Stop

```bash
make down
```

This keeps the database, so the next `make demo` adds to it. To delete the
collected data as well, run `docker compose down -v`.

## Change the data

The simulator draws its data from a seed, so every clone gets the same numbers
for the same hours. To get different ones:

1. Copy the settings file: `cp .env.example .env`.
2. Change `SEED` in `.env`.
3. Delete the old data with `docker compose down -v`. Otherwise the new rows sit
   beside the old ones and the totals count both.
4. Run `make demo`.

## If it fails

- `port is already allocated`: another program holds one of the four ports.
  Stop it, then run `make demo` again.
- `password authentication failed`: `DATABASE_URL` in `.env` or your shell
  points at another database. Compare it with `.env.example`.
- A service is `unhealthy`: read its log with `docker compose logs simulator`,
  or `grafana` or `postgres`.

Next, [run the steps of a cycle one at a time](first-collection-cycle.md).
