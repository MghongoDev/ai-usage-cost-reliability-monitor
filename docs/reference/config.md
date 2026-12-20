# Configuration reference

The monitor reads its settings from the environment, in
`src/monitor/config.py`, which loads a `.env` file when present. The defaults
suit the Compose services, so a local run needs no `.env`.

## Settings

| Variable | Default | Purpose |
| --- | --- | --- |
| DATABASE_URL | `postgresql://monitor:***@localhost:55434/monitor` | Postgres connection string. Local runs use the compose Postgres; deployed runs use the Render connection string. |
| GRAFANA_DB_PASSWORD | (empty) | Password of `grafana_reader`, the role Grafana reads the database as. Empty means `grafana` on a local database; any other database needs a value (ADR-0012). |
| ANTHROPIC_BASE_URL | `http://localhost:8001/anthropic` | Base URL for the Anthropic provider or simulator. |
| OPENAI_BASE_URL | `http://localhost:8001/openai` | Base URL for the OpenAI provider or simulator. |
| ANTHROPIC_ADMIN_KEY | (empty) | Admin key for Anthropic. The simulator ignores it; a real run sets it. |
| OPENAI_ADMIN_KEY | (empty) | Admin key for OpenAI. |
| ANTHROPIC_PROBE_KEY | (empty) | Probe key for Anthropic: a key that may call the message API. `probe` refuses to run when it equals the admin key (ADR-0005). |
| OPENAI_PROBE_KEY | (empty) | Probe key for OpenAI. |
| ANTHROPIC_PROBE_MODEL | `claude-haiku-5-5` | The model Anthropic probes call. |
| OPENAI_PROBE_MODEL | `gpt-4o-mini` | The model OpenAI probes call. |
| PROBE_DAILY_CAP_USD | 0.50 | The probe spend cap. Once today's probe spend reaches it, probes stop until UTC midnight. |
| PROBE_INTERVAL_MINUTES | 15 | How often each provider is probed. A probe may go out up to 5 minutes early, so a late probe does not make the next cycle skip (ADR-0005). At 5 or less, every run of `probe` sends one. |
| PROBE_JITTER_SECONDS | 30 | The longest random wait before each probe. |
| SLACK_WEBHOOK_URL | (empty) | Slack incoming webhook for alert notices. Empty means notices go to the console. |
| RULES_FILE | `rules.yaml` | The rules the `rules` command evaluates. |
| BUDGETS_FILE | `budgets.yaml` | The monthly budgets `load-budgets` stores (ADR-0013). |
| DASHBOARD_URL | `http://localhost:3000/d/overview` | Dashboard link in every alert notice. |
| RUNBOOK_BASE_URL | the repository's `docs/how-to/runbooks/` on GitHub | Prefix for each rule's runbook link. |
| HEALTHCHECKS_PING_URL | (empty) | Dead-man's switch ping URL. Defined but not yet wired to a sink. |
| RAW_PAYLOAD_RETENTION_DAYS | 14 | Days to keep raw payloads. `monitor prune-raw` deletes older ones every cycle (ADR-0004). |
| SEED | 42 | Simulator seed. The same seed gives the same data (ADR-0010). Delete the old data when you change it ([Quick start](../tutorials/quickstart.md#change-the-data)). |
| SCENARIOS_FILE | scenarios.yaml | The scenarios the simulator injects ([scenarios reference](scenarios.md)). The Compose simulator always uses `scenarios.yaml`. |

## Environment file

- To change a setting, copy `.env.example` to `.env` and edit it.
- Compose reads `SEED` and `GRAFANA_DB_PASSWORD` from the same file. After
  changing either, run `make up`. A new `GRAFANA_DB_PASSWORD` also needs
  `make migrate`, which sets it on the database role.
- `.env` is gitignored. Never commit real keys.
- The scheduled workflow sets `DATABASE_URL` and the two base URLs itself, for
  a database that lasts one run. Its only secret is `HEALTHCHECKS_IO_URL`. #49
  points it at a lasting database.

## Where the settings are used

- The collector, probe, and rules commands use `DATABASE_URL`,
  `ANTHROPIC_BASE_URL`, `OPENAI_BASE_URL`, and the two admin keys.
- The scheduled workflow's last step pings healthchecks via the repository secret
  `HEALTHCHECKS_IO_URL` (the URL itself on success, `/fail` on failure). The
  `HEALTHCHECKS_PING_URL` config setting is defined but not consumed by
  monitor code yet.
- The rules command reads `RULES_FILE`, and sends each notice to Slack when
  `SLACK_WEBHOOK_URL` is set, otherwise to the console. Every notice carries
  `DASHBOARD_URL` and the rule's runbook under `RUNBOOK_BASE_URL`.
- `HEALTHCHECKS_PING_URL` is configured but not yet read by monitor code.
- The `load-budgets` command reads `BUDGETS_FILE`.
- The `prune-raw` command reads `RAW_PAYLOAD_RETENTION_DAYS`.

## Related

- Build and entrypoints are declared in the Makefile and pyproject.toml;
  the `monitor` CLI subcommand runs the collector, probe, rules, and
  control plane.
