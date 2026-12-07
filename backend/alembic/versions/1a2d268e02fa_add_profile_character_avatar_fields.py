"""add profile character avatar fields

Revision ID: 1a2d268e02fa
Revises: 25d990f4f872
Create Date: 2026-12-05 15:21:03.821543

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '1a2d268e02fa'
down_revision: Union[str, Sequence[str], None] = '25d990f4f872'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        """
        ALTER TABLE profiles
            ADD COLUMN IF NOT EXISTS profile_photo_mode TEXT NOT NULL DEFAULT 'real_cutout',
            ADD COLUMN IF NOT EXISTS profile_photo_character_consent_at TIMESTAMPTZ NULL,
            ADD COLUMN IF NOT EXISTS profile_photo_character_key TEXT NULL,
            ADD COLUMN IF NOT EXISTS profile_photo_character_style TEXT NULL,
            ADD COLUMN IF NOT EXISTS profile_photo_character_version INTEGER NOT NULL DEFAULT 0
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint WHERE conname = 'ck_profiles_profile_photo_mode'
            ) THEN
                ALTER TABLE profiles
                    ADD CONSTRAINT ck_profiles_profile_photo_mode
                    CHECK (profile_photo_mode IN ('real_cutout', 'character_avatar'));
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("ALTER TABLE profiles DROP CONSTRAINT IF EXISTS ck_profiles_profile_photo_mode")
    op.execute(
        """
        ALTER TABLE profiles
            DROP COLUMN IF EXISTS profile_photo_character_version,
            DROP COLUMN IF EXISTS profile_photo_character_style,
            DROP COLUMN IF EXISTS profile_photo_character_key,
            DROP COLUMN IF EXISTS profile_photo_character_consent_at,
            DROP COLUMN IF EXISTS profile_photo_mode
        """
    )
