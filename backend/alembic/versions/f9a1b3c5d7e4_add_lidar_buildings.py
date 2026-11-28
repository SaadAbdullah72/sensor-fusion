"""add lidar_buildings and lidar_evaluation

Revision ID: f9a1b3c5d7e4
Revises: e8b2c4d6f013
"""
from alembic import op

revision = "f9a1b3c5d7e4"
down_revision = "e8b2c4d6f013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS lidar_buildings (
            id               SERIAL PRIMARY KEY,
            observation_id   INTEGER NOT NULL
                             REFERENCES observations(observation_id) ON DELETE CASCADE,
            method           VARCHAR(30) NOT NULL,
            footprint        GEOMETRY(POLYGON, 4326) NOT NULL,
            area_m2          REAL,
            height_m         REAL,
            status           VARCHAR(30) NOT NULL,
            osm_overlap      REAL,
            provider_overlap REAL,
            created_at       TIMESTAMPTZ DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_lidar_buildings_geom "
        "ON lidar_buildings USING GIST (footprint)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_lidar_buildings_obs "
        "ON lidar_buildings (observation_id, method)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS lidar_evaluation (
            observation_id INTEGER NOT NULL
                           REFERENCES observations(observation_id) ON DELETE CASCADE,
            method         VARCHAR(30) NOT NULL,
            metrics        JSONB NOT NULL,
            updated_at     TIMESTAMPTZ DEFAULT now(),
            PRIMARY KEY (observation_id, method)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS lidar_evaluation")
    op.execute("DROP TABLE IF EXISTS lidar_buildings")