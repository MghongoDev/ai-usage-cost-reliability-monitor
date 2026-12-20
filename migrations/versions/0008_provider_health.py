"""provider_health: a provider's availability, latency and burn rate (issue #45, ADR-0014).

provider_health(as_of, lookback) has one row per provider for the probes sent
in the `lookback` before `as_of`. The burn rule, the Reliability dashboard
and the control plane all read it, so they agree on what counts as down.

- up, down: probes the provider answered, and probes it failed.
- availability_pct: up as a share of both. NULL when there is neither.
- unknown_pct: the share of the window's hours with neither.
- burn_rate: the error rate over the 1% error budget of a 99% target.
- p50_ms, p95_ms, p99_ms: latency of the probes the provider answered.
- outcomes: how many probes had each outcome, as JSON.

The migration also drops sloe_metric, which no command ever wrote to.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Adding the window's seconds, not its days, keeps a day 24 hours long in a
# session time zone that changes its clocks.
PROVIDER_HEALTH = """
CREATE FUNCTION provider_health(as_of timestamptz, lookback interval)
RETURNS TABLE (
    provider text,
    up bigint,
    down bigint,
    availability_pct numeric,
    unknown_pct numeric,
    burn_rate numeric,
    p50_ms double precision,
    p95_ms double precision,
    p99_ms double precision,
    outcomes jsonb
)
LANGUAGE sql STABLE
AS $$
WITH probe AS (
    SELECT
        r.provider,
        r.outcome,
        r.latency_ms,
        -- Any other outcome is a fault on our side, which leaves this NULL.
        CASE
            WHEN r.outcome = 'ok' THEN true
            WHEN r.outcome IN ('server_error', 'overloaded', 'timeout', 'network') THEN false
        END AS is_up,
        floor(extract(epoch FROM as_of - r.probed_at) / 3600) AS hours_ago
    FROM probe_result r
    WHERE r.probed_at > as_of - make_interval(secs => extract(epoch FROM lookback)::float8)
      AND r.probed_at <= as_of
),
measured AS (
    SELECT
        b.provider,
        count(*) FILTER (WHERE b.is_up) AS up,
        count(*) FILTER (WHERE NOT b.is_up) AS down,
        count(DISTINCT b.hours_ago) FILTER (WHERE b.is_up IS NOT NULL) AS known_hours,
        percentile_cont(ARRAY[0.5, 0.95, 0.99]) WITHIN GROUP (ORDER BY b.latency_ms)
            FILTER (WHERE b.is_up) AS latency
    FROM probe b
    GROUP BY b.provider
),
mix AS (
    SELECT n.provider, jsonb_object_agg(n.outcome, n.probes) AS outcomes
    FROM (
        SELECT b.provider, b.outcome, count(*) AS probes
        FROM probe b
        GROUP BY b.provider, b.outcome
    ) n
    GROUP BY n.provider
)
SELECT
    p.provider,
    coalesce(m.up, 0),
    coalesce(m.down, 0),
    100.0 * m.up / nullif(m.up + m.down, 0),
    100 - 100.0 * coalesce(m.known_hours, 0) / ceil(extract(epoch FROM lookback) / 3600),
    m.down / nullif(m.up + m.down, 0)::numeric / 0.01,
    m.latency[1],
    m.latency[2],
    m.latency[3],
    coalesce(x.outcomes, '{}')
FROM (VALUES ('anthropic'), ('openai')) AS p (provider)
LEFT JOIN measured m ON m.provider = p.provider
LEFT JOIN mix x ON x.provider = p.provider
ORDER BY p.provider
$$
"""


def upgrade() -> None:
    op.execute(PROVIDER_HEALTH)
    op.drop_table("sloe_metric")


def downgrade() -> None:
    op.create_table(
        "sloe_metric",
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("slo_name", sa.Text(), nullable=False),
        sa.Column("window", sa.Text(), nullable=False),
        sa.Column("start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("availability_pct", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("error_budget_burn_pct", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column(
            "captured_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("provider", "slo_name", "window", "start", "end"),
    )
    op.create_index(
        "ix_sloe_metric_provider_slo_name_window",
        "sloe_metric",
        ["provider", "slo_name", "window"],
    )
    op.create_index("ix_sloe_metric_start_end", "sloe_metric", ["provider", "start", "end"])
    op.execute("DROP FUNCTION provider_health(timestamptz, interval)")
