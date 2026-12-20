"""Create grafana_reader, the read-only role Grafana connects as (issue #43, ADR-0012).

The role can read every table in the public schema, including tables that
later migrations add, except raw_payload, which holds provider responses no
panel needs. It has no password here, so no secret is in git;
`monitor set-grafana-password` sets one.

A role belongs to the whole Postgres cluster, not to one database, so the
upgrade accepts a role that another database's migration already made.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$ BEGIN
            CREATE ROLE grafana_reader LOGIN;
        EXCEPTION WHEN duplicate_object OR unique_violation THEN
            NULL;
        END $$
        """
    )
    op.execute("GRANT USAGE ON SCHEMA public TO grafana_reader")
    op.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO grafana_reader")
    op.execute("REVOKE SELECT ON raw_payload FROM grafana_reader")
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO grafana_reader")


def downgrade() -> None:
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE SELECT ON TABLES FROM grafana_reader"
    )
    op.execute("REVOKE SELECT ON ALL TABLES IN SCHEMA public FROM grafana_reader")
    op.execute("REVOKE USAGE ON SCHEMA public FROM grafana_reader")
    # Another database in the cluster may still grant the role something.
    op.execute(
        """
        DO $$ BEGIN
            DROP ROLE grafana_reader;
        EXCEPTION WHEN dependent_objects_still_exist THEN
            NULL;
        END $$
        """
    )
