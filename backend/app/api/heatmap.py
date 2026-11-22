from typing import Literal, Optional

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.observations import BBox, bbox_param
from app.database import get_db
from app.models.detection import Detection
from app.services.detection_style import DEFAULT_MIN_CONF
router = APIRouter(prefix="/heatmap", tags=["heatmap"])

# Number of observation footprints overlapping each grid cell.
# Early/late demo copies (file_path contains '#') are excluded so they
# don't double-count their parent flight.
_OBSERVATION_GRID = sa.text(
    """
    WITH cells AS (
        SELECT ST_MakeEnvelope(
                   CAST(:min_lon AS double precision) + i * CAST(:dx AS double precision),
                   CAST(:min_lat AS double precision) + j * CAST(:dy AS double precision),
                   CAST(:min_lon AS double precision) + (i + 1) * CAST(:dx AS double precision),
                   CAST(:min_lat AS double precision) + (j + 1) * CAST(:dy AS double precision),
                   4326
               ) AS cell
        FROM generate_series(0, CAST(:n AS integer) - 1) AS i,
             generate_series(0, CAST(:n AS integer) - 1) AS j
    )
    SELECT ST_Y(ST_Centroid(cell)) AS lat,
           ST_X(ST_Centroid(cell)) AS lon,
           count(*) AS n
    FROM cells
    JOIN observations o ON ST_Intersects(o.footprint, cell)
    WHERE POSITION('#' IN o.file_path) = 0
    GROUP BY cell
    """
)


@router.get("")
def heatmap(
    layer: Literal["observations", "detections"],
    grid: int = Query(40, ge=5, le=100),
    min_conf: float = Query(DEFAULT_MIN_CONF, ge=0, le=1),
    class_name: Optional[str] = None,
    bbox: Optional[BBox] = Depends(bbox_param),
    db: Session = Depends(get_db),
):
    """Heatmap points as [lat, lon, weight] plus the weight that means 'hottest'."""
    if bbox is None:
        raise HTTPException(status_code=422, detail="A bbox is required")

    if layer == "observations":
        rows = db.execute(
            _OBSERVATION_GRID,
            {
                "min_lon": bbox.min_lon,
                "min_lat": bbox.min_lat,
                "dx": (bbox.max_lon - bbox.min_lon) / grid,
                "dy": (bbox.max_lat - bbox.min_lat) / grid,
                "n": grid,
            },
        ).all()

        points = [[float(lat), float(lon), int(n)] for lat, lon, n in rows]
        hottest = max((p[2] for p in points), default=1)

    else:
        query = db.query(
            func.ST_Y(Detection.location), func.ST_X(Detection.location)
        ).filter(
            func.ST_Intersects(
                Detection.location, func.ST_MakeEnvelope(*bbox, 4326)
            ),
            Detection.confidence >= min_conf,
        )

        if class_name:
            query = query.filter(Detection.class_name == class_name)

        points = [[float(lat), float(lon), 1.0] for lat, lon in query.all()]
        hottest = 3.0  # about three nearby detections saturate the colour

    return {
        "layer": layer,
        "count": len(points),
        "max": hottest,
        "points": points,
    }