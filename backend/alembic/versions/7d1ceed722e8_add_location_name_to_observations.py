"""add location_name to observations

Revision ID: 7d1ceed722e8
Revises: a619efb452e5
Create Date: 2026-09-16 18:28:02.939573

"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.

revision: str = '7d1ceed722e8'
down_revision: Union[str, None] = 'a619efb452e5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

def upgrade() -> None:
    op.execute("ALTER TABLE observations ADD COLUMN IF NOT EXISTS location_name TEXT")

def downgrade() -> None:
    op.execute("ALTER TABLE observations DROP COLUMN IF EXISTS location_name")