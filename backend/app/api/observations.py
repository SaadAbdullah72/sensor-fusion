
import os
from datetime import datetime
from typing import Any, NamedTuple, Optional, cast

import sqlalchemy as sa  # pyright: ignore[reportMissingImports]
from fastapi import APIRouter, Depends, HTTPException, Query  # pyright: ignore[reportMissingImports]
from geoalchemy2 import Geography, WKBElement  # pyright: ignore[reportMissingImports]
from geoalchemy2.shape import to_shape  # pyright: ignore[reportMissingImports]
from sqlalchemy import func  # pyright: ignore[reportMissingImports]
from sqlalchemy.orm import Session  # pyright: ignore[reportMissingImports]

from app.database import get_db
from app.models.observation import Observation
from app.models.sensor import Sensor


router = APIRouter()


# =========================================================
# SHARED HELPERS
# =========================================================

class BBox(NamedTuple):
    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float


def bbox_param(
    min_lon: Optional[float] = Query(
        None,
        description="Bounding box min longitude",
    ),
    min_lat: Optional[float] = Query(
        None,
        description="Bounding box min latitude",
    ),
    max_lon: Optional[float] = Query(
        None,
        description="Bounding box max longitude",
    ),
    max_lat: Optional[float] = Query(
        None,
        description="Bounding box max latitude",
    ),
) -> Optional[BBox]:
    """
    Shared bounding-box validation.

    All four parameters must be supplied together,
    or none must be supplied.

    Invalid bounding boxes return HTTP 422.

    Longitude is intentionally not clamped to +/-180,
    allowing wrapped Leaflet map coordinates.
    """

    values = (
        min_lon,
        min_lat,
        max_lon,
        max_lat,
    )

    # No bounding box supplied.
    if all(value is None for value in values):
        return None

    # Partial bounding box supplied.
    if any(value is None for value in values):
        raise HTTPException(
            status_code=422,
            detail=(
                "min_lon, min_lat, max_lon and max_lat "
                "must all be provided together"
            ),
        )

    # Coordinate ordering validation.
    if min_lon >= max_lon or min_lat >= max_lat:
        raise HTTPException(
            status_code=422,
            detail=(
                "min_lon/min_lat must be smaller than "
                "max_lon/max_lat"
            ),
        )

    # Latitude must always remain geographically valid.
    if min_lat < -90 or max_lat > 90:
        raise HTTPException(
            status_code=422,
            detail="Latitude must be between -90 and 90",
        )

    return BBox(
        min_lon,
        min_lat,
        max_lon,
        max_lat,
    )


# ---------------------------------------------------------
# Shared observation filters
# ---------------------------------------------------------

def _apply_filters(
    query,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    bbox: Optional[BBox] = None,
):
    """
    Apply shared date and spatial filters.
    """

    if start is not None:
        query = query.filter(
            Observation.acquired_at >= start
        )

    if end is not None:
        query = query.filter(
            Observation.acquired_at <= end
        )

    if bbox is not None:
        envelope = func.ST_MakeEnvelope(
            *bbox,
            4326,
        )

        query = query.filter(
            func.ST_Intersects(
                Observation.footprint,
                envelope,
            )
        )

    return query


# ---------------------------------------------------------
# Single observation serializer
# ---------------------------------------------------------

def _serialize(
    obs: Observation,
    sensor_name: str,
    sensor_type: str,
) -> dict:
    """
    Convert an Observation database model into
    the standard API response format.

    All observation endpoints use this serializer.
    """

    return {
        "observation_id": obs.observation_id,

        "sensor_id": obs.sensor_id,

        "sensor_name": sensor_name,

        "sensor_type": sensor_type,

        "acquired_at": obs.acquired_at,

        "footprint_wkt": (
            to_shape(
                cast(
                    WKBElement,
                    obs.footprint,
                )
            ).wkt
            if obs.footprint is not None
            else None
        ),

        "resolution_m": (
            float(
                cast(
                    Any,
                    obs.resolution_m,
                )
            )
            if obs.resolution_m is not None
            else None
        ),

        "crs": obs.crs,

        "file_path": obs.file_path,

        "file_format": obs.file_format,

        "location_name": obs.location_name,

        "preview_url": (
            f"/previews/{os.path.basename(obs.preview_path)}"
            if obs.preview_path
            else None
        ),
    }


# ---------------------------------------------------------
# Shared observation query
# ---------------------------------------------------------

def _observation_query(db: Session):
    """
    Observation query with sensor metadata.

    Joining Sensor here ensures sensor_name and
    sensor_type are available to every observation
    endpoint.
    """

    return (
        db.query(
            Observation,
            Sensor.name,
            Sensor.sensor_type,
        )
        .join(
            Sensor,
            Observation.sensor_id == Sensor.sensor_id,
        )
    )


# =========================================================
# SENSORS
# =========================================================

@router.get("/sensors")
def list_sensors(
    db: Session = Depends(get_db),
):
    """
    Return the registered sensors.

    This is the authoritative source of sensor IDs,
    names and sensor types.
    """

    sensors = (
        db.query(Sensor)
        .order_by(Sensor.sensor_id)
        .all()
    )

    return [
        {
            "sensor_id": sensor.sensor_id,
            "name": sensor.name,
            "sensor_type": sensor.sensor_type,
        }
        for sensor in sensors
    ]


# =========================================================
# SENSOR / OBSERVATION STATISTICS
# Exactly two database queries
# =========================================================

@router.get("/stats")
def get_stats(
    db: Session = Depends(get_db),
):
    """
    Return real observation statistics for the dashboard.

    Query 1:
        Grouped observation counts and latest timestamps
        for every registered sensor.

    Query 2:
        Latest observation location for each sensor,
        using PostgreSQL DISTINCT ON.

    Query count remains two regardless of sensor count.
    """

    # -----------------------------------------------------
    # QUERY 1: Counts and latest observation timestamps
    # -----------------------------------------------------

    rows = (
        db.query(
            Sensor.sensor_id,
            Sensor.name,
            Sensor.sensor_type,
            func.count(
                Observation.observation_id
            ),
            func.max(
                Observation.acquired_at
            ),
        )
        .outerjoin(
            Observation,
            Observation.sensor_id == Sensor.sensor_id,
        )
        .group_by(
            Sensor.sensor_id,
            Sensor.name,
            Sensor.sensor_type,
        )
        .order_by(
            Sensor.sensor_id
        )
        .all()
    )

    # -----------------------------------------------------
    # QUERY 2: Latest observation location per sensor
    # -----------------------------------------------------

    # PostgreSQL DISTINCT ON selects the first row
    # for each sensor after ordering by acquired_at DESC.

    last_locations = dict(
        db.query(
            Observation.sensor_id,
            Observation.location_name,
        )
        .distinct(
            Observation.sensor_id
        )
        .order_by(
            Observation.sensor_id,
            Observation.acquired_at.desc(),
            Observation.observation_id.desc(),
        )
        .all()
    )

    # -----------------------------------------------------
    # BUILD SENSOR STATISTICS
    # -----------------------------------------------------

    per_sensor = [
        {
            "sensor_id": sensor_id,

            "name": name,

            "sensor_type": sensor_type,

            "count": count,

            "last_acquired_at": last_acquired,

            "last_location_name": last_locations.get(
                sensor_id
            ),
        }

        for (
            sensor_id,
            name,
            sensor_type,
            count,
            last_acquired,
        ) in rows
    ]

    # -----------------------------------------------------
    # RETURN DASHBOARD STATISTICS
    # -----------------------------------------------------

    return {
        "total_observations": sum(
            sensor["count"]
            for sensor in per_sensor
        ),

        "total_sensors": len(per_sensor),

        "per_sensor": per_sensor,
    }


# =========================================================
# LIST OBSERVATIONS
# =========================================================

@router.get("/observations")
def list_observations(
    db: Session = Depends(get_db),

    sensor_id: Optional[int] = Query(
        None,
        description="Filter by sensor_id",
    ),

    start: Optional[datetime] = Query(
        None,
        description="acquired_at >= start",
    ),

    end: Optional[datetime] = Query(
        None,
        description="acquired_at <= end",
    ),

    bbox: Optional[BBox] = Depends(bbox_param),
):
    """
    Return observation metadata.

    Optional filters:
        sensor_id
        start
        end
        bounding box

    Every result includes sensor_name and sensor_type.
    """

    query = _observation_query(db)

    # -----------------------------------------------------
    # SENSOR FILTER
    # -----------------------------------------------------

    if sensor_id is not None:
        query = query.filter(
            Observation.sensor_id == sensor_id
        )

    # -----------------------------------------------------
    # DATE AND SPATIAL FILTERS
    # -----------------------------------------------------

    query = _apply_filters(
        query,
        start,
        end,
        bbox,
    )

    # -----------------------------------------------------
    # EXECUTE AND SERIALIZE
    # -----------------------------------------------------

    results = query.all()

    return [
        _serialize(
            obs,
            sensor_name,
            sensor_type,
        )

        for (
            obs,
            sensor_name,
            sensor_type,
        ) in results
    ]


# =========================================================
# COVERAGE SUMMARY
# =========================================================

@router.get("/observations/coverage")
def coverage_summary(
    db: Session = Depends(get_db),

    start: Optional[datetime] = Query(
        None,
        description="Filter: acquired_at >= start",
    ),

    end: Optional[datetime] = Query(
        None,
        description="Filter: acquired_at <= end",
    ),

    bbox: Optional[BBox] = Depends(bbox_param),
):
    """
    Identify which distinct sensors have observations
    within a requested time range and/or bounding box.

    fusion_possible is true when more than one sensor
    has observations in the selected area and period.
    """

    query = (
        db.query(
            Observation.observation_id,
            Sensor.name,
        )
        .join(
            Sensor,
            Observation.sensor_id == Sensor.sensor_id,
        )
    )

    # -----------------------------------------------------
    # SHARED FILTERS
    # -----------------------------------------------------

    query = _apply_filters(
        query,
        start,
        end,
        bbox,
    )

    # -----------------------------------------------------
    # GROUP OBSERVATIONS BY SENSOR
    # -----------------------------------------------------

    sensors_present: dict[str, list[int]] = {}

    for observation_id, sensor_name in query.all():
        sensors_present.setdefault(
            sensor_name,
            [],
        ).append(
            observation_id
        )

    # -----------------------------------------------------
    # RETURN COVERAGE SUMMARY
    # -----------------------------------------------------

    return {
        "distinct_sensors_found": len(
            sensors_present
        ),

        "fusion_possible": (
            len(sensors_present) > 1
        ),

        "sensors": sensors_present,
    }


# =========================================================
# NEAREST OBSERVATIONS
# Used by GeoAI when a bbox returns no observations
# =========================================================

@router.get("/observations/nearest")
def nearest_observations(
    lat: float = Query(
        ...,
        ge=-90,
        le=90,
        description="Latitude",
    ),

    lon: float = Query(
        ...,
        description="Longitude",
    ),

    limit: int = Query(
        3,
        ge=1,
        le=20,
        description="Maximum number of nearby observations",
    ),

    db: Session = Depends(get_db),
):
    """
    Return the closest observations to a geographic point.

    Uses PostGIS Geography and ST_Distance to calculate
    geodesic distance in metres.

    The API returns distance_km in kilometres.

    Every result includes sensor_name and sensor_type.
    """

    # -----------------------------------------------------
    # CREATE GEOGRAPHIC POINT
    # -----------------------------------------------------

    point = sa.cast(
        func.ST_SetSRID(
            func.ST_MakePoint(
                lon,
                lat,
            ),
            4326,
        ),
        Geography,
    )

    # -----------------------------------------------------
    # CALCULATE GEODESIC DISTANCE
    # -----------------------------------------------------

    distance_m = func.ST_Distance(
        sa.cast(
            Observation.footprint,
            Geography,
        ),
        point,
    )

    # -----------------------------------------------------
    # QUERY NEAREST OBSERVATIONS
    # -----------------------------------------------------

    rows = (
        db.query(
            Observation,
            Sensor.name,
            Sensor.sensor_type,
            distance_m.label("distance_m"),
        )
        .join(
            Sensor,
            Observation.sensor_id == Sensor.sensor_id,
        )
        .filter(
            Observation.footprint.isnot(None)
        )
        .order_by(
            distance_m.asc()
        )
        .limit(
            limit
        )
        .all()
    )

    # -----------------------------------------------------
    # SERIALIZE RESULTS
    # -----------------------------------------------------

    return [
        {
            **_serialize(
                obs,
                sensor_name,
                sensor_type,
            ),

            "distance_km": round(
                float(dist) / 1000,
                1,
            ),
        }

        for (
            obs,
            sensor_name,
            sensor_type,
            dist,
        ) in rows
    ]
