"""Format decision and post feedback event ORM models."""

import datetime
from typing import Any, Dict, Optional
import uuid

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class FormatDecisionLog(Base):
    """Audit log of every editorial + media format choice made by the pipeline."""

    __tablename__ = "format_decision_logs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    user_id: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    run_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    post_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    algorithm_version: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="v1"
    )
    chosen_post_format: Mapped[str] = mapped_column(Text, nullable=False)
    chosen_media_format: Mapped[str] = mapped_column(Text, nullable=False)
    candidate_scores: Mapped[Dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    context_features: Mapped[Dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    exploration_flag: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    fallback_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "chosen_media_format IN ('text_only', 'branded_card', 'ai_image')",
            name="ck_format_decision_logs_media_format",
        ),
        Index("ix_format_decision_logs_user_created", "user_id", "created_at"),
    )


class PostFeedbackEvent(Base):
    """Append-only event stream recording user approvals, edits, and publish outcomes."""

    __tablename__ = "post_feedback_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    decision_log_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    channel: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="system"
    )
    payload: Mapped[Dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "event_type IN ('approved', 'rejected', 'expired', 'paragraph_removed', 'paragraph_restored', 'published', 'publish_failed')",
            name="ck_post_feedback_events_event_type",
        ),
        CheckConstraint(
            "channel IN ('slack', 'email_link', 'dashboard', 'system')",
            name="ck_post_feedback_events_channel",
        ),
        Index("ix_post_feedback_events_user_created", "user_id", "created_at"),
        Index("ix_post_feedback_events_post_event", "post_id", "event_type"),
    )
