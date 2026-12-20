"""The daily probe spend cap: estimate today's probe spend and record skips.

Today's spend is the input and output tokens stored in probe_result since UTC
midnight, priced from price_table at the newest price in effect on that day. Probe
input is priced as uncached input. When the spend reaches the cap, or the
probe model has no price, the probe is skipped and a probe_skip row records
why. An unpriced model fails closed, because its spend cannot be bounded.

Issues: #37, #44 (newest price). ADRs: 0005, 0013.
"""

from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal

from sqlalchemy import Connection, text

SPEND_CAP = "spend_cap"
UNPRICED = "unpriced"


@dataclass(frozen=True)
class Skip:
    """Why one provider's probe was not sent."""

    provider: str
    reason: str
    spent_usd: Decimal | None
    cap_usd: Decimal


def _in_effect(alias: str, moment: str) -> str:
    """SQL: price row *alias* is in effect on the UTC date of timestamp *moment*.

    The date is taken in UTC, so the session time zone cannot shift a probe
    onto the next or previous day's price.
    """
    day = f"CAST({moment} AT TIME ZONE 'UTC' AS date)"
    return (
        f"{alias}.effective_from <= {day} "
        f"AND ({alias}.effective_to IS NULL OR {alias}.effective_to > {day})"
    )


def _newest_price(token_class: str) -> str:
    """SQL: the newest price in effect when probe *r* ran, the one daily_cost would use."""
    return (
        "SELECT p.usd_per_million FROM price_table p"
        " WHERE p.provider = r.provider AND p.model = r.model"
        f" AND p.token_class = '{token_class}' AND {_in_effect('p', 'r.probed_at')}"
        " ORDER BY p.effective_from DESC LIMIT 1"
    )


def _day_start(now: datetime) -> datetime:
    return datetime.combine(now.date(), time(0), tzinfo=now.tzinfo)


def _is_priced(conn: Connection, provider: str, model: str, now: datetime) -> bool:
    count = conn.execute(
        text(
            """
            SELECT count(DISTINCT p.token_class) FROM price_table p
            WHERE p.provider = :provider AND p.model = :model
              AND p.token_class IN ('input_uncached', 'output')
              AND """
            + _in_effect("p", "CAST(:now AS timestamptz)")
        ),
        {"provider": provider, "model": model, "now": now},
    ).scalar_one()
    return bool(count == 2)


def spend_today(conn: Connection, now: datetime) -> Decimal:
    """Estimated USD spent on probes since UTC midnight, across all providers."""
    spent = conn.execute(
        text(
            """
            SELECT COALESCE(SUM(
                COALESCE(r.input_tokens, 0) * pin.usd_per_million
                + COALESCE(r.output_tokens, 0) * pout.usd_per_million
            ) / 1000000, 0)
            FROM probe_result r
            CROSS JOIN LATERAL ("""
            + _newest_price("input_uncached")
            + """) pin
            CROSS JOIN LATERAL ("""
            + _newest_price("output")
            + """) pout
            WHERE r.probed_at >= :day_start AND r.probed_at <= :now
            """
        ),
        {"day_start": _day_start(now), "now": now},
    ).scalar_one()
    return Decimal(spent)


def check(
    conn: Connection, provider: str, model: str, now: datetime, cap_usd: float
) -> Skip | None:
    """Return why the probe must be skipped, or None when it may run."""
    cap = Decimal(str(cap_usd))
    if not _is_priced(conn, provider, model, now):
        return Skip(provider, UNPRICED, None, cap)
    spent = spend_today(conn, now)
    if spent >= cap:
        return Skip(provider, SPEND_CAP, spent, cap)
    return None


def record_skip(conn: Connection, skip: Skip, now: datetime) -> None:
    """Store a skipped probe in probe_skip."""
    conn.execute(
        text(
            """
            INSERT INTO probe_skip (provider, skipped_at, reason, spent_usd, cap_usd)
            VALUES (:provider, :skipped_at, :reason, :spent_usd, :cap_usd)
            """
        ),
        {
            "provider": skip.provider,
            "skipped_at": now,
            "reason": skip.reason,
            "spent_usd": skip.spent_usd,
            "cap_usd": skip.cap_usd,
        },
    )
