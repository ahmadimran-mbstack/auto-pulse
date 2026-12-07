"""merge format decisions and image/brand heads

Revision ID: 32a5f6ee40e0
Revises: 7815f4c8cc09, c4d5e6f7a8b0
Create Date: 2026-12-05 12:59:06.708816

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '32a5f6ee40e0'
down_revision: Union[str, Sequence[str], None] = ('7815f4c8cc09', 'c4d5e6f7a8b0')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
