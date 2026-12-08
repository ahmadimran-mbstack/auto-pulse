"""add profile photo to profiles

Revision ID: bb89e228dac8
Revises: 32a5f6ee40e0
Create Date: 2026-12-05 13:13:51.519456

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'bb89e228dac8'
down_revision: Union[str, Sequence[str], None] = '32a5f6ee40e0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        """
        ALTER TABLE profiles
            ADD COLUMN IF NOT EXISTS profile_photo_key TEXT NULL,
            ADD COLUMN IF NOT EXISTS profile_photo_thumb_key TEXT NULL
        """
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(
        """
        ALTER TABLE profiles
            DROP COLUMN IF EXISTS profile_photo_thumb_key,
            DROP COLUMN IF EXISTS profile_photo_key
        """
    )
