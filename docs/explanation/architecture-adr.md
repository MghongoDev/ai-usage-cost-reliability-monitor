# Architecture decision records

The ADRs below govern the deployment, the data flow and the alert lifecycle.

## ADR 0001: GitHub Actions cron drives collection, Render serves Grafana

- Source: `docs/adr/0001-gh-actions-cron-render-grafana.md`

GitHub Actions is the scheduler and CI runner. A cron workflow runs every
15 minutes and executes `collect`, `probe`, and `rules` as separate jobs,
each against a service container running PostgreSQL. A separate free Render
service runs Grafana and reads the control plane.

The extra cost is the database and network hops per cycle.

## ADR 0002: Deployment architecture

- Source: `docs/adr/0002-deployment-architecture.md`

The system is split into two free-service tiers: GitHub Actions for the
scheduler, Render for Grafana. The database is a Postgres 18 container
started by compose locally and a managed Postgres on Render for Grafana.

The database stays in the workflow container so the cycle is fast and the
blast radius is small. Grafana runs where it is read, not where the data is
written.

## ADR 0003: Alert lifecycle

- Source: `docs/adr/0003-alert-lifecycle.md`

Rules are listed in `rules.yaml`. A rule returns the subjects whose condition
holds now; the engine keeps each alert's state in `alert_event` and decides
when to send a fire notice, a reminder or a resolve notice. Notices go out
after the database commit, so a restart never resends one. The cost is that a
crash between commit and send loses that notice.

## Index

| ADR | Decision |
| --- | --- |
| 0001 | GitHub Actions cron drives collection; Render serves Grafana |
| 0002 | Deployment architecture: GitHub Actions scheduler + Render free services |
| 0003 | Alert lifecycle: rules in YAML, state in alert_event, notices sent after commit |

## Related

- The README describes the components at a glance.
- The control-plane reference documents the HTTP API Grafana reads.
