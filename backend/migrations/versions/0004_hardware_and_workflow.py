"""Add device health and workflow metadata.

Revision ID: 0004_hardware_and_workflow
Revises: 0003_partner_workflows
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa


revision = "0004_hardware_and_workflow"
down_revision = "0003_partner_workflows"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    def has_column(table, column):
        return column in {item["name"] for item in inspector.get_columns(table)}

    if not has_column("devices", "connection_status"):
        op.add_column("devices", sa.Column("connection_status", sa.String(length=32), nullable=True))
    if not has_column("devices", "health_status"):
        op.add_column("devices", sa.Column("health_status", sa.String(length=32), nullable=True))
    if not has_column("devices", "last_error"):
        op.add_column("devices", sa.Column("last_error", sa.Text(), nullable=True))
    if not has_column("device_telemetry", "incident_id"):
        op.add_column("device_telemetry", sa.Column("incident_id", sa.Integer(), nullable=True))
    if not has_column("device_telemetry", "validation_status"):
        op.add_column("device_telemetry", sa.Column("validation_status", sa.String(length=32), nullable=True))


def downgrade():
    pass
