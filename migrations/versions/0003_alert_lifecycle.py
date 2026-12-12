"""Alert lifecycle state on alert_event (issue #39, ADR-0003).

Adds what a notice needs to say where and how much (provider, scope, key,
amount), and what the lifecycle needs to survive a restart: the number of
consecutive true and false evaluations, and when the alert was last
evaluated. `fire_count` now counts transitions to firing.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TEXT_COLUMNS = ("provider", "scope_id", "api_key_id", "amount")
_STREAKS = ("true_streak", "clear_streak")


def upgrade() -> None:
    for name in _TEXT_COLUMNS:
        op.add_column("alert_event", sa.Column(name, sa.Text(), nullable=True))
    for name in _STREAKS:
        op.add_column(
            "alert_event",
            sa.Column(name, sa.Integer(), nullable=False, server_default="0"),
        )
    op.add_column(
        "alert_event",
        sa.Column("last_evaluated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_alert_event_rule_id", "alert_event", ["rule_id"])


def downgrade() -> None:
    op.drop_index("ix_alert_event_rule_id", table_name="alert_event")
    op.drop_column("alert_event", "last_evaluated_at")
    for name in reversed(_STREAKS):
        op.drop_column("alert_event", name)
    for name in reversed(_TEXT_COLUMNS):
        op.drop_column("alert_event", name)
