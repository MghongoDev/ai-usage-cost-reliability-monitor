"""Record probes skipped by the daily spend cap (issue #37, ADR-0005).

A skipped probe is not an outage, so it gets its own table instead of a
probe_result row: availability counts every probe_result outcome other than
'ok' as down. The monitor self-check alert (#42) reads this table.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "probe_skip",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column(
            "skipped_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("spent_usd", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("cap_usd", sa.Numeric(precision=12, scale=6), nullable=False),
    )
    op.create_index("ix_probe_skip_skipped_at", "probe_skip", ["skipped_at"])


def downgrade() -> None:
    op.drop_index("ix_probe_skip_skipped_at", table_name="probe_skip")
    op.drop_table("probe_skip")
