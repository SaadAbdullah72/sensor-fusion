import json
import os

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.database import get_db

router = APIRouter(prefix="/lidar-buildings", tags=["lidar-buildings"])

CHIP_DIR = "/app/data/lidar_chips"


def _ring(geojson_text):
    try:
        ring = json.loads(geojson_text)["coordinates"][0]
        return [[lat, lon] for lon, lat in ring]
    except (TypeError, ValueError, KeyError, IndexError):
        return []


@router.get("/scenes")
def lidar_scenes(db: Session = Depends(get_db)):
    scenes = db.execute(
        sa.text(
            """
            SELECT observation_id, acquired_at, location_name,
                   ST_AsGeoJSON(footprint) AS footprint
            FROM observations
            WHERE sensor_id = 3
            ORDER BY acquired_at DESC
            """
        )
    ).mappings().all()

    counts = {}
    for obs_id, method, n in db.execute(
        sa.text(
            "SELECT observation_id, method, count(*) FROM lidar_buildings "
            "GROUP BY observation_id, method"
        )
    ):
        counts.setdefault(obs_id, {})[method] = n

    return [
        {
            "observation_id": s["observation_id"],
            "acquired_at": s["acquired_at"],
            "location_name": s["location_name"],
            "footprint": _ring(s["footprint"]),
            "counts": counts.get(s["observation_id"], {}),
        }
        for s in scenes
    ]


@router.get("/evaluation")
def lidar_evaluation(observation_id: int, db: Session = Depends(get_db)):
    rows = db.execute(
        sa.text(
            "SELECT method, metrics FROM lidar_evaluation WHERE observation_id = :o"
        ),
        {"o": observation_id},
    ).all()

    return {method: metrics for method, metrics in rows}


@router.get("")
def lidar_buildings(
    observation_id: int,
    method: str = "lidar-ndsm",
    db: Session = Depends(get_db),
):
    rows = db.execute(
        sa.text(
            """
            SELECT id, ST_AsGeoJSON(footprint) AS geom,
                   area_m2, height_m, status, osm_overlap, provider_overlap
            FROM lidar_buildings
            WHERE observation_id = :o AND method = :m
            ORDER BY area_m2 DESC
            """
        ),
        {"o": observation_id, "m": method},
    ).mappings().all()

    return [
        {
            "id": r["id"],
            "ring": _ring(r["geom"]),
            "area_m2": r["area_m2"],
            "height_m": r["height_m"],
            "status": r["status"],
            "osm_overlap": r["osm_overlap"],
            "provider_overlap": r["provider_overlap"],
        }
        for r in rows
    ]


@router.get("/{building_id}/chip")
def lidar_chip(building_id: int):
    """Hillshade and height-above-ground image around one footprint (rendered by the pipeline)."""
    path = os.path.join(CHIP_DIR, f"{building_id}.png")

    if not os.path.isfile(path):
        raise HTTPException(
            status_code=404,
            detail="No image for this footprint (re-run the LiDAR pipeline)",
        )

    return FileResponse(
        path,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )