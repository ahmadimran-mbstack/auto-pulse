"""add image_generation_log table

Revision ID: c3d4e5f6a7b9
Revises: b2c3d4e5f6b0
Create Date: 2026-12-02 15:15:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = "c3d4e5f6a7b9"
down_revision: Union[str, None] = "b2c3d4e5f6b0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS image_generation_log (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            user_id TEXT NOT NULL,
            post_id TEXT NULL,
            model TEXT NOT NULL,
            quality TEXT NOT NULL,
            size TEXT NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            cost_usd NUMERIC(10, 6) NOT NULL DEFAULT 0,
            attempt INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL,
            failure_reason TEXT NULL,
            is_mock BOOLEAN NOT NULL DEFAULT true,
            used_fallback_card BOOLEAN NOT NULL DEFAULT false
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_image_generation_log_user_created "
        "ON image_generation_log (user_id, created_at)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_image_generation_log_user_created")
    op.execute("DROP TABLE IF EXISTS image_generation_log")
