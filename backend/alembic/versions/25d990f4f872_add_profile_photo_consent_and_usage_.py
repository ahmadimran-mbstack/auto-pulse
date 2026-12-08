"""add profile photo consent and usage toggle

Revision ID: 25d990f4f872
Revises: bb89e228dac8
Create Date: 2026-12-05 13:39:35.858075

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '25d990f4f872'
down_revision: Union[str, Sequence[str], None] = 'bb89e228dac8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        """
        ALTER TABLE profiles
            ADD COLUMN IF NOT EXISTS profile_photo_consent_at TIMESTAMPTZ NULL,
            ADD COLUMN IF NOT EXISTS profile_photo_consent_version SMALLINT NULL,
            ADD COLUMN IF NOT EXISTS profile_photo_short_side_px INTEGER NULL,
            ADD COLUMN IF NOT EXISTS use_profile_photo_in_posts BOOLEAN NOT NULL DEFAULT FALSE
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS image_export_log (
            id BIGSERIAL PRIMARY KEY,
            user_id TEXT NOT NULL,
            post_id UUID NULL,
            preset TEXT NOT NULL,
            permission_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_image_export_log_user_created
            ON image_export_log (user_id, created_at DESC)
        """
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP INDEX IF EXISTS ix_image_export_log_user_created")
    op.execute("DROP TABLE IF EXISTS image_export_log")
    op.execute(
        """
        ALTER TABLE profiles
            DROP COLUMN IF EXISTS use_profile_photo_in_posts,
            DROP COLUMN IF EXISTS profile_photo_short_side_px,
            DROP COLUMN IF EXISTS profile_photo_consent_version,
            DROP COLUMN IF EXISTS profile_photo_consent_at
        """
    )
