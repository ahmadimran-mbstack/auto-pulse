"""Add screenshot_key column to payments table.

Revision ID: z9a8b7c6d5e4
Revises: b2c3d4e5f6b0
Create Date: 2026-12-02 13:35:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "z9a8b7c6d5e4"
down_revision = "b2c3d4e5f6b0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE payments ADD COLUMN IF NOT EXISTS screenshot_key TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE payments DROP COLUMN IF EXISTS screenshot_key")
