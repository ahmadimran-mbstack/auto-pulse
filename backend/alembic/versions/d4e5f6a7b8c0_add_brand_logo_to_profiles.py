"""add brand_logo_key and brand_logo_thumb_key to profiles

Revision ID: d4e5f6a7b8c0
Revises: c3d4e5f6a7b9
Create Date: 2026-12-03 14:15:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = "d4e5f6a7b8c0"
down_revision: Union[str, None] = "c3d4e5f6a7b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE profiles
            ADD COLUMN IF NOT EXISTS brand_logo_key TEXT NULL,
            ADD COLUMN IF NOT EXISTS brand_logo_thumb_key TEXT NULL
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE profiles
            DROP COLUMN IF EXISTS brand_logo_thumb_key,
            DROP COLUMN IF EXISTS brand_logo_key
        """
    )
