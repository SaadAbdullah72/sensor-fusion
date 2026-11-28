"""extend detection_evidence with score, area and offsets

Revision ID: e8b2c4d6f013
Revises: d7f3a1c5e902
"""
from alembic import op

revision = "e8b2c4d6f013"
down_revision = "d7f3a1c5e902"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE detection_evidence ADD COLUMN IF NOT EXISTS z_score REAL")
    op.execute("ALTER TABLE detection_evidence ADD COLUMN IF NOT EXISTS area_px INTEGER")
    op.execute("ALTER TABLE detection_evidence ADD COLUMN IF NOT EXISTS ais_offset_m REAL")
    op.execute("ALTER TABLE detection_evidence ADD COLUMN IF NOT EXISTS gfw_near_mmsis TEXT")


def downgrade() -> None:
    for col in ("gfw_near_mmsis", "ais_offset_m", "area_px", "z_score"):
        op.execute(f"ALTER TABLE detection_evidence DROP COLUMN IF EXISTS {col}")