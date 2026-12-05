"""add image wiring columns to posts and test lab runs

Revision ID: f1e2d3c4b5a6
Revises: 7815f4c8cc09
Create Date: 2026-12-05

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "f1e2d3c4b5a6"
down_revision: Union[str, None] = "7815f4c8cc09"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("posts", sa.Column("image_key", sa.Text(), nullable=True))
    op.add_column("posts", sa.Column("image_thumb_key", sa.Text(), nullable=True))
    op.add_column("posts", sa.Column("image_status", sa.Text(), nullable=True))
    op.add_column("posts", sa.Column("image_alt_text", sa.Text(), nullable=True))
    op.add_column(
        "posts",
        sa.Column("image_log_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column("posts", sa.Column("slack_file_id", sa.Text(), nullable=True))
    op.add_column("test_lab_runs", sa.Column("include_image", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("test_lab_runs", "include_image")
    op.drop_column("posts", "slack_file_id")
    op.drop_column("posts", "image_log_id")
    op.drop_column("posts", "image_alt_text")
    op.drop_column("posts", "image_status")
    op.drop_column("posts", "image_thumb_key")
    op.drop_column("posts", "image_key")
