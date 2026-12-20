"""Views that price usage and set it beside the bill (issue #44, ADR-0013).

daily_cost has one row per provider, UTC day, scope, key and model. It prices
the day's tokens at the price in effect on that day: the newest price_table
row that has started and has not ended, where effective_to is the first day
the price no longer applies. A model that lacks any of the four prices has a
NULL estimate and unpriced = true.

daily_reconciliation has one row per provider, UTC day and scope that has
usage, a bill or both. unpriced_tokens counts the usage its estimate leaves
out.

Grafana's role can read both through the default privileges migration 0006
set (ADR-0012).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DAILY_COST = """
CREATE VIEW daily_cost AS
SELECT
    u.provider,
    u.day,
    u.scope_id,
    u.api_key_id,
    u.model,
    u.input_uncached + u.input_cached + u.cache_creation + u.output_tokens AS tokens,
    e.usd AS estimated_usd,
    e.usd IS NULL AS unpriced
FROM (
    SELECT
        provider,
        (bucket_start AT TIME ZONE 'UTC')::date AS day,
        scope_id,
        api_key_id,
        model,
        sum(input_uncached) AS input_uncached,
        sum(input_cached) AS input_cached,
        sum(cache_creation) AS cache_creation,
        sum(output_tokens) AS output_tokens
    FROM usage_fact
    GROUP BY 1, 2, 3, 4, 5
) u
LEFT JOIN LATERAL (
    SELECT
        max(usd_per_million) FILTER (WHERE token_class = 'input_uncached') AS input_uncached,
        max(usd_per_million) FILTER (WHERE token_class = 'input_cached') AS input_cached,
        max(usd_per_million) FILTER (WHERE token_class = 'cache_creation') AS cache_creation,
        max(usd_per_million) FILTER (WHERE token_class = 'output') AS output
    FROM (
        SELECT DISTINCT ON (token_class) token_class, usd_per_million
        FROM price_table
        WHERE provider = u.provider
          AND model = u.model
          AND effective_from <= u.day
          AND (effective_to IS NULL OR effective_to > u.day)
        ORDER BY token_class, effective_from DESC
    ) in_effect
) p ON true
-- A missing price is NULL, which makes the whole sum NULL.
CROSS JOIN LATERAL (
    SELECT (
        u.input_uncached * p.input_uncached
        + u.input_cached * p.input_cached
        + u.cache_creation * p.cache_creation
        + u.output_tokens * p.output
    ) / 1000000 AS usd
) e
"""

DAILY_RECONCILIATION = """
CREATE VIEW daily_reconciliation AS
SELECT
    coalesce(e.provider, b.provider) AS provider,
    coalesce(e.day, b.day) AS day,
    coalesce(e.scope_id, b.scope_id) AS scope_id,
    e.estimated_usd,
    b.billed_usd,
    abs(e.estimated_usd - b.billed_usd) / nullif(b.billed_usd, 0) * 100 AS recon_error_pct,
    coalesce(e.unpriced_tokens, 0) AS unpriced_tokens
FROM (
    SELECT
        provider,
        day,
        scope_id,
        coalesce(scope_id, '~') AS scope_key,
        sum(estimated_usd) AS estimated_usd,
        sum(tokens) FILTER (WHERE unpriced) AS unpriced_tokens
    FROM daily_cost
    GROUP BY provider, day, scope_id
) e
FULL JOIN (
    SELECT provider, day, scope_id, scope_key, sum(amount_usd) AS billed_usd
    FROM cost_fact
    GROUP BY provider, day, scope_id, scope_key
) b ON b.provider = e.provider AND b.day = e.day AND b.scope_key = e.scope_key
"""


def upgrade() -> None:
    op.execute(DAILY_COST)
    op.execute(DAILY_RECONCILIATION)


def downgrade() -> None:
    op.execute("DROP VIEW daily_reconciliation")
    op.execute("DROP VIEW daily_cost")
