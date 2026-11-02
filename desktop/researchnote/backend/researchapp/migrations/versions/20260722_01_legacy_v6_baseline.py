"""Normalize pre-Alembic stores and establish the schema-v6 baseline.

Revision ID: 20260722_01
Revises: none
"""

from __future__ import annotations

from alembic import op

from backend.researchapp.migrations.v6_baseline import apply_schema_upgrade


revision = "20260722_01"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    driver_connection = bind.connection.driver_connection
    apply_schema_upgrade(driver_connection)


def downgrade() -> None:
    raise RuntimeError(
        "ResearchApp schema downgrades are intentionally unsupported; restore a verified backup"
    )
