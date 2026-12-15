"""Track the last update time for legacy incident records.

Revision ID: 0002_incident_updated_at
Revises: 0001_platform_foundation
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect


revision = "0002_incident_updated_at"
down_revision = "0001_platform_foundation"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    columns = {column["name"] for column in inspect(bind).get_columns("incidents")}
    if "updated_at" not in columns:
        op.add_column(
            "incidents",
            sa.Column(
                "updated_at",
                sa.DateTime(),
                nullable=True,
            ),
        )
        columns.add("updated_at")

    if "created_at" in columns:
        op.execute(
            sa.text(
                "UPDATE incidents SET updated_at = "
                "COALESCE(updated_at, created_at, CURRENT_TIMESTAMP)"
            )
        )
    else:
        op.execute(
            sa.text(
                "UPDATE incidents SET updated_at = COALESCE(updated_at, CURRENT_TIMESTAMP)"
            )
        )

    if bind.dialect.name == "sqlite":
        op.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_incidents_updated_at_insert
            AFTER INSERT ON incidents
            FOR EACH ROW
            WHEN NEW.updated_at IS NULL
            BEGIN
                UPDATE incidents
                SET updated_at = CURRENT_TIMESTAMP
                WHERE id = NEW.id;
            END
            """
        )
        op.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_incidents_updated_at
            AFTER UPDATE ON incidents
            FOR EACH ROW
            WHEN NEW.updated_at IS OLD.updated_at
            BEGIN
                UPDATE incidents
                SET updated_at = CURRENT_TIMESTAMP
                WHERE id = NEW.id;
            END
            """
        )
    else:
        op.alter_column(
            "incidents",
            "updated_at",
            existing_type=sa.DateTime(),
            server_default=sa.func.current_timestamp(),
        )


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS trg_incidents_updated_at_insert")
        op.execute("DROP TRIGGER IF EXISTS trg_incidents_updated_at")
