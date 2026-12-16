"""Add partner resource links and response workflow history.

Revision ID: 0003_partner_workflows
Revises: 0002_incident_updated_at
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa


revision = "0003_partner_workflows"
down_revision = "0002_incident_updated_at"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    def has_column(table, column):
        return column in {item["name"] for item in inspector.get_columns(table)}

    if not has_column("response_logs", "event_id"):
        op.add_column("response_logs", sa.Column("event_id", sa.Integer(), nullable=True))
    if not has_column("response_logs", "previous_status"):
        op.add_column("response_logs", sa.Column("previous_status", sa.String(length=64), nullable=True))
    if not has_column("response_logs", "new_status"):
        op.add_column("response_logs", sa.Column("new_status", sa.String(length=64), nullable=True))
    if not has_column("response_logs", "responsible_actor_id"):
        op.add_column("response_logs", sa.Column("responsible_actor_id", sa.Integer(), nullable=True))
    if not has_column("response_logs", "related_resource_type"):
        op.add_column("response_logs", sa.Column("related_resource_type", sa.String(length=32), nullable=True))
    if not has_column("response_logs", "related_resource_id"):
        op.add_column("response_logs", sa.Column("related_resource_id", sa.String(length=64), nullable=True))

    if not has_column("devices", "api_key_hash"):
        op.add_column("devices", sa.Column("api_key_hash", sa.String(length=64), nullable=True))
    if not has_column("devices", "device_type"):
        op.add_column("devices", sa.Column("device_type", sa.String(length=32), nullable=True))
    if not has_column("devices", "integration_type"):
        op.add_column("devices", sa.Column("integration_type", sa.String(length=32), nullable=True))

    notification_columns = {
        "declined_at": sa.Column("declined_at", sa.DateTime()),
        "decline_reason": sa.Column("decline_reason", sa.Text()),
        "expires_at": sa.Column("expires_at", sa.DateTime()),
        "updated_at": sa.Column("updated_at", sa.DateTime()),
    }
    for name, column in notification_columns.items():
        if not has_column("hospital_notifications", name):
            op.add_column("hospital_notifications", column)

    tables = set(inspector.get_table_names())
    if "organization_resource_links" not in tables:
        op.create_table(
            "organization_resource_links",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("resource_type", sa.String(length=32), nullable=False),
            sa.Column("resource_id", sa.Integer(), nullable=False),
            sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp()),
            sa.UniqueConstraint("organization_id", "resource_type", "resource_id", name="uq_org_resource_link"),
        )
    if "ambulance_assignments" not in tables:
        op.create_table(
            "ambulance_assignments",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("incident_id", sa.Integer(), sa.ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("ambulance_id", sa.Integer(), sa.ForeignKey("ambulances.id", ondelete="CASCADE"), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("changed_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp()),
            sa.Column("changed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
            sa.Column("reason", sa.Text()),
        )
        op.create_index("ix_ambulance_assignment_incident_changed", "ambulance_assignments", ["incident_id", "changed_at"])
    if "ambulance_status_history" not in tables:
        op.create_table(
            "ambulance_status_history",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("ambulance_id", sa.Integer(), sa.ForeignKey("ambulances.id", ondelete="CASCADE"), nullable=False),
            sa.Column("incident_id", sa.Integer(), sa.ForeignKey("incidents.id", ondelete="SET NULL")),
            sa.Column("previous_status", sa.String(length=32)),
            sa.Column("new_status", sa.String(length=32), nullable=False),
            sa.Column("changed_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp()),
            sa.Column("changed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        )
        op.create_index("ix_ambulance_status_history_changed", "ambulance_status_history", ["ambulance_id", "changed_at"])


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in ("ambulance_status_history", "ambulance_assignments", "organization_resource_links"):
        if table in inspector.get_table_names():
            op.drop_table(table)
