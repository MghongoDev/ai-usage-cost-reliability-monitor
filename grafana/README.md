# Grafana dashboards

Grafana loads everything here when it starts, so dashboard changes go through
a pull request. It reads Postgres directly, as a role that cannot write
([ADR-0012](../docs/adr/0012-grafana-reads-postgres-as-a-read-only-role.md)).

```bash
make up        # starts Grafana with Postgres and the simulator
make migrate   # creates Grafana's role and sets its password
make collect   # gives the panels data to show
```

Open <http://localhost:3000/d/overview>. Nobody needs to log in, and nobody can
edit a dashboard in the browser.

## Files

- `provisioning/datasources/postgres.yml`: the database connection. Compose
  supplies the host, database name and password.
- `provisioning/dashboards/files.yml`: tells Grafana to load `dashboards/`.
- `dashboards/overview.json`: the overview dashboard.
- `dashboards/cost.json`: the Cost dashboard.
- `dashboards/reliability.json`: the Reliability dashboard.

## The overview dashboard

| Panel | Shows |
| --- | --- |
| Billed spend by provider | Daily bills, in UTC days |
| Billed spend by scope | Bills per workspace or project |
| Tokens by provider | Tokens over time |
| Tokens by scope | Tokens per workspace or project |
| Tokens by key | Tokens per API key, with the key's latest name |
| Models without a price | Models in use that cost estimates leave out; empty when every model has a price |

The buttons at the top of each dashboard open the others for the same time
range.

Alert notices link to the overview through `DASHBOARD_URL`, so keep its `uid`
as `overview`.

## The Cost dashboard

Open <http://localhost:3000/d/cost>.

| Panel | Shows |
| --- | --- |
| Estimated cost by scope | Priced usage per workspace or project |
| Estimated cost by key | Priced usage per API key, and the tokens left out for want of a price |
| Reconciliation error by provider | How far each day's estimate is from the bill |
| Reconciliation by scope and day | Each scope's estimate, bill, error and unpriced tokens |

[Monitoring cost](../docs/explanation/monitoring-cost.md) explains how to read
a reconciliation error.

## The Reliability dashboard

Open <http://localhost:3000/d/reliability>. It needs probes: run `make probe`.

| Panel | Shows |
| --- | --- |
| Availability | The share of probes answered over 1 hour, 24 hours and 30 days, and the share of hours that are unknown |
| Latency | p50, p95 and p99 of the answered probes, over the same windows |
| Fast burn rate (1 hour) | How fast the last hour spends the error budget, with the alert's limit |
| Slow burn rate (24 hours) | The same for the last 24 hours |
| Error mix | Failed probes by outcome |

[ADR-0014](../docs/adr/0014-provider-health-comes-from-probes.md) says which
outcomes count as down. The dashed lines repeat the limits in `rules.yaml`, and
a test fails if the two differ.

## Change a panel

Edit the JSON file and restart Grafana with `docker compose restart grafana`.
`tests/test_grafana_dashboards.py` runs every panel's SQL as Grafana's role
after a collect. Add a new panel's title there.

## If a panel shows an error

- `password authentication failed`: run `make migrate`. If you set
  `GRAFANA_DB_PASSWORD` in `.env`, run `docker compose up -d grafana` too, so
  Grafana uses the same value.
- `permission denied for table`: the role cannot read that table. Only
  `raw_payload` is blocked on purpose.
- `No data`: run `make collect` and `make probe`, or choose a longer time range.
