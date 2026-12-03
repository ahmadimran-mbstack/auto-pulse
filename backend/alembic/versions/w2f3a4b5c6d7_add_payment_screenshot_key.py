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
    op.add_column("payments", sa.Column("screenshot_key", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("payments", "screenshot_key")
