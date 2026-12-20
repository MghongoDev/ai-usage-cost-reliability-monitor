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

## The overview dashboard

| Panel | Shows |
| --- | --- |
| Billed spend by provider | Daily bills, in UTC days |
| Billed spend by scope | Bills per workspace or project |
| Tokens by provider | Tokens over time |
| Tokens by scope | Tokens per workspace or project |
| Tokens by key | Tokens per API key, with the key's latest name |
| Models without a price | Models in use that cost estimates leave out; empty when every model has a price |

Alert notices link to this dashboard through `DASHBOARD_URL`, so keep its `uid`
as `overview`.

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
- `No data`: run `make collect`, or choose a longer time range.
