"""add preview_path to observations

Revision ID: f6935face092
Revises: 7d1ceed722e8
Create Date: 2026-09-17 21:59:13.330185

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'f6935face092'
down_revision: Union[str, None] = '7d1ceed722e8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE observations ADD COLUMN IF NOT EXISTS preview_path TEXT")

def downgrade() -> None:
    op.execute("ALTER TABLE observations DROP COLUMN IF EXISTS preview_path")