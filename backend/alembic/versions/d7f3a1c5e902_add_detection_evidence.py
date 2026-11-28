"""add detection_evidence table

Revision ID: d7f3a1c5e902
Revises: c4a8e2d9b7f1
"""
from alembic import op

revision = "d7f3a1c5e902"
down_revision = "c4a8e2d9b7f1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS detection_evidence (
            detection_id      INTEGER PRIMARY KEY
                              REFERENCES detections(id) ON DELETE CASCADE,
            status            VARCHAR(30) NOT NULL,
            ais_mmsi          VARCHAR(20),
            ais_length_m      REAL,
            gfw_mmsi          VARCHAR(20),
            gfw_length_m      REAL,
            repeats_in_scenes INTEGER,
            updated_at        TIMESTAMPTZ DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_detection_evidence_status "
        "ON detection_evidence (status)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS detection_evidence")