# Security posture

The monitor handles admin keys for two AI platforms and stores normalized
data, profiles, and alerts. This page describes the controls and the open
wiring points.

## Keys

- Admin keys are only needed for the admin-scoped API endpoints the
  collector calls.
- Keys are held in environment variables and in the `.env` file, which is
  gitignored. The deployed instance reads them from GitHub Actions
  repository secrets.
- With the simulator any non-empty key passes the auth check, so a fresh
  clone can run without keys.

## Network

- The control plane binds to `127.0.0.1` by default and is meant to be
  read only by clients on the same machine.
- The GitHub Actions jobs run on `ubuntu-latest` and reach the database on
  a service container named `postgres` on port 5432.
- Grafana lets anyone who can open it view the dashboards, and nobody log in.
  It reads the database as a role that cannot write, and cannot read
  `raw_payload`
  ([ADR-0012](../adr/0012-grafana-reads-postgres-as-a-read-only-role.md)).
- Compose publishes Postgres, the simulator and Grafana on `127.0.0.1` only,
  because the local database password is in the repository.
- The simulator's container runs as a user without root rights.

## Data

- The `raw_payload` table keeps the raw API bodies for schema-drift
  investigation. Retention is a policy decision, not a table default.
- The `alert_event` table is indexed on fingerprint and state for fast
  reads.

## Credential hygiene

- All secrets are GitHub Actions repository secrets, referenced via
  `${{ secrets.X }}` in the workflow YAML.
- No secrets are committed to git. The `.env` file is gitignored.
- Admin keys are created on the provider console, imported into GitHub
  Actions secrets, and never stored in the repo.
- The collector wraps the admin key in a read-only transport that raises
  on any non-GET or non-HEAD method.
- CI fails when Trivy finds a high or critical secret, vulnerability or
  Dockerfile fault ([ADR-0015](../adr/0015-checks-that-block-a-merge.md)).

## Open wiring points

- `HEALTHCHECKS_PING_URL` is defined in `config.py` but no code reads it
  yet. The scheduler pings healthchecks through the repository secret
  `HEALTHCHECKS_IO_URL` in the workflow's last step.
- When `SLACK_WEBHOOK_URL` is set, the `rules` command POSTs each alert
  notice to it. The URL lives only in a GitHub Actions secret (ADR-0003).
