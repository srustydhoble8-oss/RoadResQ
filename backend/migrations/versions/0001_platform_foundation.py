"""Create normalized identity, verification, and audit tables.

Revision ID: 0001_platform_foundation
Revises:
Create Date: 2026-12-14
"""
from alembic import op
from sqlalchemy import select

from backend.models import Base, Role


revision = "0001_platform_foundation"
down_revision = None
branch_labels = None
depends_on = None


DEFAULT_ROLES = (
    ("administrator", "Manages users, roles, and system configuration."),
    ("dispatcher", "Coordinates incident and resource assignment workflows."),
    ("responder", "Reviews incidents and verifies incident locations."),
    ("hospital_partner", "Manages an authenticated hospital organization."),
    ("ambulance_partner", "Manages authenticated ambulance resources."),
    ("analyst", "Accesses appropriately de-identified operational analytics."),
)


def upgrade():
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)
    roles = Role.__table__
    existing = set(bind.execute(select(roles.c.name)).scalars())
    for name, description in DEFAULT_ROLES:
        if name not in existing:
            bind.execute(roles.insert().values(name=name, description=description))


def downgrade():
    bind = op.get_bind()
    new_tables = {
        "audit_logs",
        "incident_verifications",
        "incident_status_history",
        "incident_locations",
        "authentication_sessions",
        "organization_members",
        "user_roles",
        "organizations",
        "roles",
        "users",
    }
    tables = [table for table in reversed(Base.metadata.sorted_tables) if table.name in new_tables]
    Base.metadata.drop_all(bind=bind, tables=tables, checkfirst=True)
