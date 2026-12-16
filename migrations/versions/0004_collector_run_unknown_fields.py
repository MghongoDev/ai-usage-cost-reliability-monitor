"""Store the unknown response field count with each collector run (issue #36, ADR-0004).

The normalizers count response fields they do not recognize. Until now the
count was discarded; keeping it on collector_run makes provider schema drift
visible and queryable after the fact.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "collector_run",
        sa.Column("unknown_fields", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("collector_run", "unknown_fields")
