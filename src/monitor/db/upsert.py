"""Idempotent upserts and the collect runner.

Every run re-pulls the trailing window and upserts, so re-running produces
identical row counts. Each run is recorded in collector_run (source, window,
rows, unknown response fields, success, error), and every page the run fetched
is stored in raw_payload. prune_raw_payloads deletes pages older than the
retention period (ADR-0004).

Every function that stamps rows with a time takes it as `now`, the cycle time,
so a cycle can run at a past time (#62, ADR-0011).

Issues: #35, #36, #54, #62. The source supplies its own provider and endpoint labels, so
a run is never attributed to a different provider.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import Connection, text

from monitor.collectors.base import UsageSource

logger = logging.getLogger(__name__)


class UpsertRows(Protocol):
    """A function that upserts rows fetched at *now* and returns how many it wrote."""

    def __call__(self, conn: Connection, rows: list[dict[str, Any]], *, now: datetime) -> int: ...


def upsert_usage_rows(conn: Connection, rows: list[dict[str, Any]], *, now: datetime) -> int:
    """Upsert usage_fact rows fetched at *now*. Returns the number of rows written."""
    if not rows:
        return 0
    import json

    # Serialize the extra jsonb field; psycopg can't adapt a dict directly.
    rows = [{**row, "extra": json.dumps(row.get("extra", {})), "now": now} for row in rows]
    stmt = text(
        """
        INSERT INTO usage_fact (
            provider, bucket_start, bucket_width, scope_id, api_key_id, model,
            requests, input_uncached, input_cached, cache_creation, output_tokens, extra,
            fetched_at
        ) VALUES (
            :provider, :bucket_start, :bucket_width, :scope_id, :api_key_id, :model,
            :requests, :input_uncached, :input_cached, :cache_creation, :output_tokens,
            CAST(:extra AS jsonb), :now
        )
        ON CONFLICT (provider, bucket_start, bucket_width, dims_key)
        DO UPDATE SET
            requests = EXCLUDED.requests,
            input_uncached = EXCLUDED.input_uncached,
            input_cached = EXCLUDED.input_cached,
            cache_creation = EXCLUDED.cache_creation,
            output_tokens = EXCLUDED.output_tokens,
            extra = EXCLUDED.extra,
            fetched_at = EXCLUDED.fetched_at
        """
    )
    conn.execute(stmt, rows)
    return len(rows)


def record_raw_payload(
    conn: Connection,
    provider: str,
    endpoint: str,
    params: dict[str, Any],
    body: dict[str, Any],
    *,
    now: datetime,
) -> None:
    """Store a raw payload fetched at *now*, for schema-drift investigation."""
    import json

    conn.execute(
        text(
            """
            INSERT INTO raw_payload (provider, endpoint, params, body, fetched_at)
            VALUES (:provider, :endpoint, :params, :body, :now)
            """
        ),
        {
            "provider": provider,
            "endpoint": endpoint,
            "params": json.dumps(params),
            "body": json.dumps(body),
            "now": now,
        },
    )


def log_unknown_fields(provider: str, endpoint: str, count: int) -> None:
    """Warn when an endpoint's responses carried fields the normalizer does not know."""
    if count:
        logger.warning(
            "%s %s responses carried %d unknown fields; see raw_payload",
            provider,
            endpoint,
            count,
        )


def prune_raw_payloads(conn: Connection, now: datetime, retention_days: int) -> int:
    """Delete raw payloads fetched more than *retention_days* before *now*. Returns the count."""
    result = conn.execute(
        text("DELETE FROM raw_payload WHERE fetched_at < :now - make_interval(days => :days)"),
        {"now": now, "days": retention_days},
    )
    return result.rowcount


def record_collector_run(
    conn: Connection,
    source: str,
    window_start: str | int,
    window_end: str | int,
    rows_written: int,
    success: bool,
    error: str | None = None,
    unknown_fields: int = 0,
    *,
    now: datetime,
) -> None:
    """Record a collector run made at *now*.

    The window bounds may be ISO strings or Unix-second integers.
    """

    def _to_ts(val: str | int) -> str:
        if isinstance(val, int):
            return datetime.fromtimestamp(val, tz=UTC).isoformat()
        return val

    conn.execute(
        text(
            """
            INSERT INTO collector_run (
                source, window_start, window_end, rows_written, unknown_fields,
                success, error, started_at, finished_at
            )
            VALUES (
                :source, :window_start, :window_end, :rows_written, :unknown_fields,
                :success, :error, :now, :now
            )
            """
        ),
        {
            "source": source,
            "window_start": _to_ts(window_start),
            "window_end": _to_ts(window_end),
            "rows_written": rows_written,
            "unknown_fields": unknown_fields,
            "success": success,
            "error": error,
            "now": now,
        },
    )


def upsert_key_inventory_rows(
    conn: Connection, rows: list[dict[str, Any]], *, now: datetime
) -> int:
    """Upsert the key snapshot for the UTC date of *now*. Returns the number of rows written."""
    if not rows:
        return 0
    import json

    stmt = text(
        """
        INSERT INTO key_inventory (
            provider, snapshot_date, api_key_id, scope_id, name, status,
            owner, created_at, last_used_at, extra, fetched_at
        ) VALUES (
            :provider, :snapshot_date, :api_key_id, :scope_id, :name, :status,
            :owner, :created_at, :last_used_at, CAST(:extra AS jsonb), :now
        )
        ON CONFLICT (provider, snapshot_date, api_key_id)
        DO UPDATE SET
            scope_id = EXCLUDED.scope_id,
            name = EXCLUDED.name,
            status = EXCLUDED.status,
            owner = EXCLUDED.owner,
            created_at = EXCLUDED.created_at,
            last_used_at = EXCLUDED.last_used_at,
            extra = EXCLUDED.extra,
            fetched_at = EXCLUDED.fetched_at
        """
    )
    stamp = {"snapshot_date": now.astimezone(UTC).date(), "now": now}
    rows = [{**r, "extra": json.dumps(r.get("extra", {})), **stamp} for r in rows]
    conn.execute(stmt, rows)
    return len(rows)


def upsert_cost_rows(conn: Connection, rows: list[dict[str, Any]], *, now: datetime) -> int:
    """Upsert cost_fact rows fetched at *now*. Returns the number of rows written."""
    if not rows:
        return 0
    stmt = text(
        """
        INSERT INTO cost_fact (
            provider, day, scope_id, line_item, amount_usd, description, cost_type,
            fetched_at
        )
        VALUES (
            :provider, :day, :scope_id, :line_item, :amount_usd, :description, :cost_type,
            :now
        )
        ON CONFLICT (provider, day, scope_key, line_item)
        DO UPDATE SET
            amount_usd = EXCLUDED.amount_usd,
            description = EXCLUDED.description,
            cost_type = EXCLUDED.cost_type,
            fetched_at = EXCLUDED.fetched_at
        """
    )
    conn.execute(stmt, [{**row, "now": now} for row in rows])
    return len(rows)


def estimated_cost_query(conn: Connection) -> Any:
    """Estimated cost per hour/key/model from usage times price.

    Models with no price row show cost as NULL (unpriced), never zero.
    """
    stmt = text(
        """
        SELECT
            u.provider,
            u.bucket_start,
            u.api_key_id,
            u.model,
            u.input_uncached,
            u.input_cached,
            u.cache_creation,
            u.output_tokens,
            CASE
                WHEN p.input_uncached IS NULL OR p.input_cached IS NULL
                     OR p.cache_creation IS NULL OR p.output IS NULL
                THEN NULL
                ELSE (
                    u.input_uncached * p.input_uncached / 1000000.0
                    + u.input_cached * p.input_cached / 1000000.0
                    + u.cache_creation * p.cache_creation / 1000000.0
                    + u.output_tokens * p.output / 1000000.0
                )
            END AS estimated_cost_usd,
            CASE
                WHEN p.input_uncached IS NULL OR p.input_cached IS NULL
                     OR p.cache_creation IS NULL OR p.output IS NULL
                THEN TRUE
                ELSE FALSE
            END AS unpriced
        FROM usage_fact u
        LEFT JOIN (
            SELECT provider, model,
                MAX(CASE WHEN token_class = 'input_uncached'
                    THEN usd_per_million END) AS input_uncached,
                MAX(CASE WHEN token_class = 'input_cached'
                    THEN usd_per_million END) AS input_cached,
                MAX(CASE WHEN token_class = 'cache_creation'
                    THEN usd_per_million END) AS cache_creation,
                MAX(CASE WHEN token_class = 'output'
                    THEN usd_per_million END) AS output
            FROM price_table
            WHERE effective_from <= CURRENT_DATE
              AND (effective_to IS NULL OR effective_to >= CURRENT_DATE)
            GROUP BY provider, model
        ) p ON p.model = u.model AND p.provider = u.provider
        ORDER BY u.bucket_start DESC, u.provider, u.api_key_id
        """
    )
    return conn.execute(stmt).fetchall()


def reconciliation_query(conn: Connection) -> Any:
    """Estimated vs billed cost per scope per day, with recon_error_pct."""
    stmt = text(
        """
        SELECT
            e.provider,
            e.scope_id,
            e.day,
            e.estimated_usd,
            b.billed_usd,
            CASE
                WHEN b.billed_usd IS NULL OR b.billed_usd = 0 THEN NULL
                ELSE ABS(e.estimated_usd - b.billed_usd) / b.billed_usd * 100
            END AS recon_error_pct
        FROM (
            SELECT u.provider, u.scope_id, u.bucket_start::date AS day,
                SUM(
                    u.input_uncached * p.input_uncached / 1000000.0
                    + u.input_cached * p.input_cached / 1000000.0
                    + u.cache_creation * p.cache_creation / 1000000.0
                    + u.output_tokens * p.output / 1000000.0
                ) AS estimated_usd
            FROM usage_fact u
            LEFT JOIN (
                SELECT provider, model,
                    MAX(CASE WHEN token_class = 'input_uncached'
                        THEN usd_per_million END) AS input_uncached,
                    MAX(CASE WHEN token_class = 'input_cached'
                        THEN usd_per_million END) AS input_cached,
                    MAX(CASE WHEN token_class = 'cache_creation'
                        THEN usd_per_million END) AS cache_creation,
                    MAX(CASE WHEN token_class = 'output'
                        THEN usd_per_million END) AS output
                FROM price_table
                WHERE effective_from <= CURRENT_DATE
                  AND (effective_to IS NULL OR effective_to >= CURRENT_DATE)
                GROUP BY provider, model
            ) p ON p.model = u.model AND p.provider = u.provider
            WHERE p.input_uncached IS NOT NULL
            GROUP BY u.provider, u.scope_id, u.bucket_start::date
        ) e
        FULL OUTER JOIN (
            SELECT provider, scope_id, day, SUM(amount_usd) AS billed_usd
            FROM cost_fact
            GROUP BY provider, scope_id, day
        ) b ON b.provider = e.provider AND b.scope_id = e.scope_id AND b.day = e.day
        ORDER BY e.day, e.provider, e.scope_id
        """
    )
    return conn.execute(stmt).fetchall()


def budget_projection_query(conn: Connection, month: str, *, now: datetime) -> Any:
    """Month-to-date, projected month-end, and percent of budget per scope.

    The projection spreads the spend so far over the days up to the UTC date of *now*.
    """
    stmt = text(
        """
        SELECT
            b.scope_id,
            b.month,
            b.amount_usd AS budget_usd,
            COALESCE(SUM(c.amount_usd), 0) AS mtd_usd,
            COALESCE(SUM(c.amount_usd), 0) / :day_of_month
                * EXTRACT(DAY FROM (
                    DATE_TRUNC('month', b.month::date)
                    + INTERVAL '1 month' - INTERVAL '1 day'
                )) AS projected_usd,
            CASE
                WHEN b.amount_usd = 0 THEN NULL
                ELSE COALESCE(SUM(c.amount_usd), 0) / b.amount_usd * 100
            END AS pct_of_budget
        FROM budget b
        LEFT JOIN cost_fact c ON c.scope_id = b.scope_id
            AND c.day >= DATE_TRUNC('month', b.month::date)
            AND c.day < DATE_TRUNC('month', b.month::date) + INTERVAL '1 month'
        WHERE b.month = :month
        GROUP BY b.scope_id, b.month, b.amount_usd
        ORDER BY b.scope_id
        """
    )
    day_of_month = now.astimezone(UTC).day
    return conn.execute(stmt, {"month": month, "day_of_month": day_of_month}).fetchall()


def upsert_price_rows(conn: Connection, rows: list[dict[str, Any]]) -> int:
    """Insert price rows, or update the price of rows already present. Returns the count."""
    for row in rows:
        conn.execute(
            text(
                """
                INSERT INTO price_table (
                    provider, model, token_class, usd_per_million, effective_from
                )
                VALUES (:provider, :model, :token_class, :usd_per_million, :effective_from)
                ON CONFLICT (provider, model, token_class, effective_from)
                DO UPDATE SET usd_per_million = EXCLUDED.usd_per_million
                """
            ),
            row,
        )
    return len(rows)


def upsert_budget_rows(conn: Connection, rows: list[dict[str, Any]]) -> int:
    """Upsert budget rows. Returns the number of rows written."""
    if not rows:
        return 0
    stmt = text(
        """
        INSERT INTO budget (scope_id, month, amount_usd)
        VALUES (:scope_id, :month, :amount_usd)
        ON CONFLICT (scope_id, month)
        DO UPDATE SET amount_usd = EXCLUDED.amount_usd
        """
    )
    conn.execute(stmt, rows)
    return len(rows)


def unused_keys_query(conn: Connection, days: int = 30, *, now: datetime) -> Any:
    """Find keys with no usage for the N days before *now*."""
    stmt = text(
        """
        SELECT k.api_key_id, k.provider, k.name, k.owner, k.status
        FROM key_inventory k
        WHERE NOT EXISTS (
            SELECT 1 FROM usage_fact u
            WHERE u.api_key_id = k.api_key_id
              AND u.provider = k.provider
              AND u.bucket_start >= :now - make_interval(days => :days)
        )
        ORDER BY k.provider, k.api_key_id
        """
    )
    return conn.execute(stmt, {"days": days, "now": now}).fetchall()


def run_collection(
    conn: Connection,
    source: UsageSource,
    window: tuple[str | int, str | int],
    bucket_width: str = "1h",
    *,
    now: datetime,
) -> int:
    """Fetch usage, upsert, and record the run at *now*. Returns rows written.

    This is the thin runner that ties fetch + upsert + record together so
    every collect cycle lands in collector_run and raw_payload.
    """
    return _record_fetch(
        conn,
        source,
        kind="usage",
        endpoint=source.usage_endpoint,
        window=window,
        fetch=lambda: source.fetch_usage(window, bucket_width=bucket_width),
        upsert=upsert_usage_rows,
        now=now,
    )


def run_cost_collection(
    conn: Connection, source: UsageSource, window: tuple[str | int, str | int], *, now: datetime
) -> int:
    """Fetch costs, upsert, and record the run as `<provider>.cost`. Returns rows written."""
    return _record_fetch(
        conn,
        source,
        kind="cost",
        endpoint=source.cost_endpoint,
        window=window,
        fetch=lambda: source.fetch_costs(window),
        upsert=upsert_cost_rows,
        now=now,
    )


def _record_fetch(
    conn: Connection,
    source: UsageSource,
    *,
    kind: str,
    endpoint: str,
    window: tuple[str | int, str | int],
    fetch: Callable[[], tuple[list[dict[str, Any]], int]],
    upsert: UpsertRows,
    now: datetime,
) -> int:
    """Run one fetch, upsert its rows, store its pages, and record it as `<provider>.<kind>`.

    A failed fetch writes its collector_run row on a separate connection, so the
    row survives the rollback of the cycle that called it (ADR-0008).
    """
    start, end = window
    run_source = f"{source.provider}.{kind}"
    try:
        rows, unknown = fetch()
        upsert(conn, rows, now=now)
        for page in source.raw_pages:
            record_raw_payload(
                conn,
                provider=source.provider,
                endpoint=page.endpoint,
                params=page.params,
                body=page.body,
                now=now,
            )
        log_unknown_fields(source.provider, endpoint, unknown)
        record_collector_run(
            conn,
            source=run_source,
            window_start=start,
            window_end=end,
            rows_written=len(rows),
            unknown_fields=unknown,
            success=True,
            now=now,
        )
        return len(rows)
    except Exception as exc:
        # The caller rolls back the cycle's data, so the failure row goes on its
        # own connection and commits even though the rest does not (ADR-0008).
        with conn.engine.begin() as own:
            record_collector_run(
                own,
                source=run_source,
                window_start=start,
                window_end=end,
                rows_written=0,
                success=False,
                error=str(exc),
                now=now,
            )
        raise
