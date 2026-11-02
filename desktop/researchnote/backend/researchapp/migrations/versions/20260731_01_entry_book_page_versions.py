"""Add immutable Entry and BookPage revisions.

Revision ID: 20260731_01
Revises: 20260722_02
"""

from __future__ import annotations

from alembic import op

from backend.researchapp.migrations.v8_asset_versions import apply_schema_upgrade


revision = "20260731_01"
down_revision = "20260722_02"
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
