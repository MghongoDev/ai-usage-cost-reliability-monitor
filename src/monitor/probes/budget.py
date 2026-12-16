"""The daily probe spend cap: estimate today's probe spend and record skips.

Today's spend is the input and output tokens stored in probe_result since UTC
midnight, priced from price_table at the price in effect on that day. Probe
input is priced as uncached input. When the spend reaches the cap, or the
probe model has no price, the probe is skipped and a probe_skip row records
why. An unpriced model fails closed, because its spend cannot be bounded.

Issue: #37. ADR: 0005.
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


def _day_start(now: datetime) -> datetime:
    return datetime.combine(now.date(), time(0), tzinfo=now.tzinfo)


def _is_priced(conn: Connection, provider: str, model: str, now: datetime) -> bool:
    count = conn.execute(
        text(
            """
            SELECT count(DISTINCT token_class) FROM price_table
            WHERE provider = :provider AND model = :model
              AND token_class IN ('input_uncached', 'output')
              AND effective_from <= CAST(:now AS date)
              AND (effective_to IS NULL OR effective_to > CAST(:now AS date))
            """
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
            JOIN price_table pin
              ON pin.provider = r.provider AND pin.model = r.model
             AND pin.token_class = 'input_uncached'
             AND pin.effective_from <= CAST(r.probed_at AS date)
             AND (pin.effective_to IS NULL OR pin.effective_to > CAST(r.probed_at AS date))
            JOIN price_table pout
              ON pout.provider = r.provider AND pout.model = r.model
             AND pout.token_class = 'output'
             AND pout.effective_from <= CAST(r.probed_at AS date)
             AND (pout.effective_to IS NULL OR pout.effective_to > CAST(r.probed_at AS date))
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
