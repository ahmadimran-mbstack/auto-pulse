"""add profile scene fields

Revision ID: 6d2faca4f412
Revises: 1a2d268e02fa
Create Date: 2026-12-05 15:45:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '6d2faca4f412'
down_revision: Union[str, Sequence[str], None] = '1a2d268e02fa'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE profiles
            ADD COLUMN IF NOT EXISTS profile_photo_scene_consent_at TIMESTAMPTZ NULL,
            ADD COLUMN IF NOT EXISTS profile_photo_scene_key TEXT NULL,
            ADD COLUMN IF NOT EXISTS profile_photo_scene_style TEXT NULL,
            ADD COLUMN IF NOT EXISTS profile_photo_scene_version INTEGER NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS profile_photo_scene_face_box JSONB NULL
    """)
    op.execute("ALTER TABLE profiles DROP CONSTRAINT IF EXISTS ck_profiles_profile_photo_mode")
    op.execute("""
        ALTER TABLE profiles
            ADD CONSTRAINT ck_profiles_profile_photo_mode
            CHECK (profile_photo_mode IN ('real_cutout', 'character_avatar', 'ai_scene'))
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE profiles DROP CONSTRAINT IF EXISTS ck_profiles_profile_photo_mode")
    op.execute("""
        ALTER TABLE profiles
            ADD CONSTRAINT ck_profiles_profile_photo_mode
            CHECK (profile_photo_mode IN ('real_cutout', 'character_avatar'))
    """)
    op.execute("""
        ALTER TABLE profiles
            DROP COLUMN IF EXISTS profile_photo_scene_face_box,
            DROP COLUMN IF EXISTS profile_photo_scene_version,
            DROP COLUMN IF EXISTS profile_photo_scene_style,
            DROP COLUMN IF EXISTS profile_photo_scene_key,
            DROP COLUMN IF EXISTS profile_photo_scene_consent_at
    """)
