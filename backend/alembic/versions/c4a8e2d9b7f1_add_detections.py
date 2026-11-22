"""add detections table

Revision ID: c4a8e2d9b7f1
Revises: f6935face092
"""
from alembic import op

revision = "c4a8e2d9b7f1"
down_revision = "f6935face092"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS detections (
            id              SERIAL PRIMARY KEY,
            observation_id  INTEGER NOT NULL
                            REFERENCES observations(observation_id) ON DELETE CASCADE,
            uav_image_id    INTEGER REFERENCES uav_images(id) ON DELETE SET NULL,
            class_name      VARCHAR(50) NOT NULL,
            confidence      REAL NOT NULL,
            location        GEOMETRY(POINT, 4326) NOT NULL,
            bbox_px         INTEGER[],
            model           VARCHAR(50),
            created_at      TIMESTAMPTZ DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_detections_location "
        "ON detections USING GIST (location)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_detections_observation "
        "ON detections (observation_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS detections")