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

FK_NAME = "fk_posts_image_log_id_image_generation_log"


def _existing_columns(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table_name)}


def _existing_fk_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {fk["name"] for fk in inspector.get_foreign_keys(table_name) if fk.get("name")}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    post_cols = _existing_columns(inspector, "posts")
    if "image_key" not in post_cols:
        op.add_column("posts", sa.Column("image_key", sa.Text(), nullable=True))
    if "image_thumb_key" not in post_cols:
        op.add_column("posts", sa.Column("image_thumb_key", sa.Text(), nullable=True))
    if "image_status" not in post_cols:
        op.add_column(
            "posts",
            sa.Column("image_status", sa.Text(), nullable=True, server_default=sa.text("'none'")),
        )
    if "image_alt_text" not in post_cols:
        op.add_column("posts", sa.Column("image_alt_text", sa.Text(), nullable=True))
    if "image_log_id" not in post_cols:
        op.add_column(
            "posts",
            sa.Column("image_log_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
    if "slack_file_id" not in post_cols:
        op.add_column("posts", sa.Column("slack_file_id", sa.Text(), nullable=True))

    post_fks = _existing_fk_names(inspector, "posts")
    if FK_NAME not in post_fks:
        op.create_foreign_key(
            FK_NAME,
            "posts",
            "image_generation_log",
            ["image_log_id"],
            ["id"],
            ondelete="SET NULL",
        )

    test_lab_cols = _existing_columns(inspector, "test_lab_runs")
    if "include_image" not in test_lab_cols:
        op.add_column(
            "test_lab_runs",
            sa.Column(
                "include_image",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    test_lab_cols = _existing_columns(inspector, "test_lab_runs")
    if "include_image" in test_lab_cols:
        op.drop_column("test_lab_runs", "include_image")

    post_fks = _existing_fk_names(inspector, "posts")
    if FK_NAME in post_fks:
        op.drop_constraint(FK_NAME, "posts", type_="foreignkey")

    post_cols = _existing_columns(inspector, "posts")
    for col_name in (
        "slack_file_id",
        "image_log_id",
        "image_alt_text",
        "image_status",
        "image_thumb_key",
        "image_key",
    ):
        if col_name in post_cols:
            op.drop_column("posts", col_name)
