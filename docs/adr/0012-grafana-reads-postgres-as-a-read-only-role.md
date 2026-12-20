# ADR-0012: Grafana reads Postgres as a read-only role

Date: 2026-12-20

Issue: #43

## Context

The dashboards need spend and usage grouped by provider, scope and key over
any time range. The control plane returns recent rows and a few counters, so
it cannot answer those questions. The database can.

Anyone who can open Grafana can view it without logging in. Grafana also lets
a viewer send their own SQL through a data source, so what a viewer can reach
is whatever Grafana's database role can reach.

## Decision

1. **Panels query Postgres with SQL.** Grafana does not use the control plane
   or its digest.
2. **Grafana logs in as `grafana_reader`.** Migration 0006 creates the role
   with `SELECT` on every table, including tables added by later migrations.
   It cannot read `raw_payload`, which holds provider responses no panel needs.
3. **The migration sets no password.** `monitor set-grafana-password` sets it
   from `GRAFANA_DB_PASSWORD`, and `make migrate` runs that command. If the
   variable is empty, a database on this machine gets the password `grafana`,
   and any other database makes the command fail.
4. **The dashboards live in git.** Grafana loads its data source and
   dashboards from `grafana/` and does not save edits made in the browser.
   Compose turns off login, so nobody can sign in as an administrator.
5. **A model is unpriced when it lacks a price for any kind of token on the
   day it was used.** The panels read this from `daily_cost` (ADR-0013).

## Consequences

- A viewer can read key names, key owners and every other column outside
  `raw_payload`. Decide whether that is acceptable before giving a deployed
  Grafana a public address (#49).
- A later migration that adds a table with provider response bodies or
  secrets must revoke `SELECT` on it from `grafana_reader`.
- Tables created by a database user other than the one that ran migration 0006
  do not get the automatic grant.
- The database user that runs migrations must be allowed to create roles.
  Render's has not been checked; #49 needs to check it.
- The scheduled workflow migrates a database on `localhost`, so it needs no
  password. Pointing it at any other database means adding the
  `GRAFANA_DB_PASSWORD` secret first.
- Bills have no per-key breakdown, so the overview shows tokens by key and no
  spend by key. The Cost dashboard shows an estimate per key.
