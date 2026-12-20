"""Configuration, loaded from the environment and .env.

The alerting settings (rules file, dashboard and runbook links) come from
issue #39 and ADR-0003. The raw payload retention period comes from issue #36
and ADR-0004. The probe keys, models, spend cap and interval come from issue
#37 and ADR-0005. Grafana's database password comes from issue #43 and
ADR-0012.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql://monitor:monitor@localhost:55434/monitor"

    # The password of grafana_reader, the role Grafana reads the database as
    # (#43, ADR-0012). May stay empty for a local database only.
    grafana_db_password: str = ""

    # Simulator or real provider base URLs. Both providers are read through
    # the same UsageSource interface, so switching is a config change.
    anthropic_base_url: str = "http://localhost:8001/anthropic"
    openai_base_url: str = "http://localhost:8001/openai"

    # Admin keys. With the simulator, any non-empty string passes its auth check.
    anthropic_admin_key: str = ""
    openai_admin_key: str = ""

    # Probe keys: dedicated low-privilege keys for the message APIs, never the
    # admin keys (#37, ADR-0005). With the simulator, any non-empty string passes.
    anthropic_probe_key: str = ""
    openai_probe_key: str = ""

    # Each provider is probed with one of its own cheap models.
    anthropic_probe_model: str = "claude-haiku-5-5"
    openai_probe_model: str = "gpt-4o-mini"

    # Probes stop for the day once their estimated spend reaches this cap.
    probe_daily_cap_usd: float = 0.50

    # Each provider is probed at most once per interval, after a random wait
    # of 0 to PROBE_JITTER_SECONDS.
    probe_interval_minutes: int = 60
    probe_jitter_seconds: int = 30

    # Alerting. Empty means the console sink.
    slack_webhook_url: str = ""

    # The rules the `rules` command evaluates (issue #39, ADR-0003).
    rules_file: str = "rules.yaml"

    # The monthly budgets `load-budgets` stores (issue #44, ADR-0013).
    budgets_file: str = "budgets.yaml"

    # Links carried by every alert notice. A rule's runbook file name is
    # appended to runbook_base_url.
    dashboard_url: str = "http://localhost:3000/d/overview"
    runbook_base_url: str = "https://github.com/MghongoDev/ai-usage-cost-reliability-monitor/blob/main/docs/how-to/runbooks/"

    # Dead-man's switch. Pinged at the end of every healthy cycle.
    healthchecks_ping_url: str = ""

    # Raw payloads older than this are deleted by `monitor prune-raw`, which
    # runs every cycle (issue #36, ADR-0004).
    raw_payload_retention_days: int = 14

    # Simulator seed, so generated data is reproducible across runs, and the
    # scenarios it injects (#38, ADR-0010).
    seed: int = 42
    scenarios_file: str = "scenarios.yaml"


settings = Settings()
