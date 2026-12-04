"""merge payment screenshot and brand logo heads

Revision ID: 7815f4c8cc09
Revises: d4e5f6a7b8c0, z9a8b7c6d5e4
Create Date: 2026-12-04 12:40:58.411476

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7815f4c8cc09'
down_revision: Union[str, Sequence[str], None] = ('d4e5f6a7b8c0', 'z9a8b7c6d5e4')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
