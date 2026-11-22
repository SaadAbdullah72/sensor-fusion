
import os

import requests  # pyright: ignore[reportMissingImports, reportMissingModuleSource]

from wkt_utils import parse_wkt_centroid


# =========================================================
# BACKEND CONFIGURATION
# =========================================================

BASE_URL = os.getenv("BACKEND_URL", "http://backend:8000")
TIMEOUT = 10


# =========================================================
# SHARED HTTP CLIENT
# =========================================================

def _get(path: str, params: dict | None = None):
    """Send a GET request to the sensor-fusion backend."""

    response = requests.get(
        f"{BASE_URL.rstrip('/')}{path}",
        params=params,
        timeout=TIMEOUT,
    )

    response.raise_for_status()

    return response.json()


# =========================================================
# GEOMETRY HELPERS
# =========================================================

def _with_centroid(obs: dict) -> dict | None:
    """Parse an observation footprint and attach its centroid."""

    centroid = parse_wkt_centroid(obs.get("footprint_wkt"))

    if centroid is None:
        return None

    return {
        **obs,
        "centroid": centroid,
    }


# =========================================================
# OBSERVATIONS INSIDE BOUNDING BOX
# =========================================================

def get_observations_in_bbox(
    min_lon,
    min_lat,
    max_lon,
    max_lat,
):
    """
    Return observations intersecting a bounding box.

    Spatial filtering is performed by the backend
    using PostGIS ST_Intersects.

    Each returned observation includes its centroid.
    Observations without valid geometry are skipped.
    """

    data = _get(
        "/observations",
        {
            "min_lon": min_lon,
            "min_lat": min_lat,
            "max_lon": max_lon,
            "max_lat": max_lat,
        },
    )

    return [
        observation
        for observation in map(_with_centroid, data)
        if observation is not None
    ]


# =========================================================
# NEAREST OBSERVATIONS
# =========================================================

def get_nearest_observations(
    lat,
    lon,
    limit=3,
):
    """
    Find the closest real observations to a geographic point.

    Distance calculation is performed by the backend
    using PostGIS ST_Distance with Geography.

    Each returned observation includes its centroid.
    Observations without valid geometry are skipped.

    Args:
        lat: Latitude of requested location.
        lon: Longitude of requested location.
        limit: Maximum number of observations to return.
    """

    data = _get(
        "/observations/nearest",
        {
            "lat": lat,
            "lon": lon,
            "limit": limit,
        },
    )

    return [
        observation
        for observation in map(_with_centroid, data)
        if observation is not None
    ]
