"""add format decision logs, post feedback events, and paragraph edit columns

Revision ID: c4d5e6f7a8b0
Revises: b2c3d4e5f6b0
Create Date: 2026-12-02 15:30:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = "c4d5e6f7a8b0"
down_revision: Union[str, None] = "b2c3d4e5f6b0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE posts
            ADD COLUMN IF NOT EXISTS media_format TEXT NOT NULL DEFAULT 'text_only',
            ADD COLUMN IF NOT EXISTS original_caption TEXT NULL,
            ADD COLUMN IF NOT EXISTS removed_paragraph_indices JSONB NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN IF NOT EXISTS format_decision_id UUID NULL
        """
    )
    op.execute("ALTER TABLE posts DROP CONSTRAINT IF EXISTS ck_posts_media_format")
    op.execute(
        """
        ALTER TABLE posts
            ADD CONSTRAINT ck_posts_media_format
            CHECK (media_format IN ('text_only', 'branded_card', 'ai_image'))
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS format_decision_logs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id TEXT NOT NULL,
            run_id UUID NULL,
            post_id UUID NULL,
            algorithm_version TEXT NOT NULL DEFAULT 'v1',
            chosen_post_format TEXT NOT NULL,
            chosen_media_format TEXT NOT NULL,
            candidate_scores JSONB NOT NULL DEFAULT '{}'::jsonb,
            context_features JSONB NOT NULL DEFAULT '{}'::jsonb,
            exploration_flag BOOLEAN NOT NULL DEFAULT false,
            fallback_reason TEXT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_format_decision_logs_media_format
                CHECK (chosen_media_format IN ('text_only', 'branded_card', 'ai_image'))
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_format_decision_logs_user_id ON format_decision_logs (user_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_format_decision_logs_run_id ON format_decision_logs (run_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_format_decision_logs_post_id ON format_decision_logs (post_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_format_decision_logs_user_created ON format_decision_logs (user_id, created_at)"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS post_feedback_events (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id TEXT NOT NULL,
            post_id UUID NOT NULL,
            decision_log_id UUID NULL,
            event_type TEXT NOT NULL,
            channel TEXT NOT NULL DEFAULT 'system',
            payload JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_post_feedback_events_event_type
                CHECK (event_type IN ('approved', 'rejected', 'expired', 'paragraph_removed', 'paragraph_restored', 'published', 'publish_failed')),
            CONSTRAINT ck_post_feedback_events_channel
                CHECK (channel IN ('slack', 'email_link', 'dashboard', 'system'))
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_post_feedback_events_post_id ON post_feedback_events (post_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_post_feedback_events_decision_log_id ON post_feedback_events (decision_log_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_post_feedback_events_user_created ON post_feedback_events (user_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_post_feedback_events_post_event ON post_feedback_events (post_id, event_type)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS post_feedback_events")
    op.execute("DROP TABLE IF EXISTS format_decision_logs")
    op.execute("ALTER TABLE posts DROP CONSTRAINT IF EXISTS ck_posts_media_format")
    op.execute(
        """
        ALTER TABLE posts
            DROP COLUMN IF EXISTS format_decision_id,
            DROP COLUMN IF EXISTS removed_paragraph_indices,
            DROP COLUMN IF EXISTS original_caption,
            DROP COLUMN IF EXISTS media_format
        """
    )
