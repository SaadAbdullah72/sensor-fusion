import json
import os

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.sar_chip import render_chip

router = APIRouter(prefix="/sar-ships", tags=["sar-ships"])

MODEL = "zscore-s1"
CHIP_DIR = "/app/data/sar_chips"


@router.get("/scenes")
def sar_scenes(db: Session = Depends(get_db)):
    """Sentinel-1 scenes with their ship counts per evidence status."""
    scenes = db.execute(
        sa.text(
            """
            SELECT observation_id, acquired_at, location_name,
                   ST_AsGeoJSON(footprint) AS footprint
            FROM observations
            WHERE sensor_id = 2
            ORDER BY acquired_at DESC
            """
        )
    ).mappings().all()

    counts = {}
    for obs_id, status, n in db.execute(
        sa.text(
            """
            SELECT d.observation_id, e.status, count(*)
            FROM detections d
            JOIN detection_evidence e ON e.detection_id = d.id
            WHERE d.class_name = 'ship' AND d.model = :m
            GROUP BY d.observation_id, e.status
            """
        ),
        {"m": MODEL},
    ):
        counts.setdefault(obs_id, {})[status] = n

    out = []
    for s in scenes:
        footprint = []
        try:
            ring = json.loads(s["footprint"])["coordinates"][0]
            footprint = [[lat, lon] for lon, lat in ring]
        except (TypeError, ValueError, KeyError, IndexError):
            pass

        c = counts.get(s["observation_id"], {})
        out.append(
            {
                "observation_id": s["observation_id"],
                "acquired_at": s["acquired_at"],
                "location_name": s["location_name"],
                "footprint": footprint,
                "ships": sum(c.values()),
                "counts": c,
            }
        )

    return out


@router.get("")
def sar_ships(observation_id: int, db: Session = Depends(get_db)):
    """Ship detections of one scene with the evidence behind each one."""
    rows = db.execute(
        sa.text(
            """
            SELECT d.id, ST_Y(d.location) AS lat, ST_X(d.location) AS lon, d.confidence,
                   e.status, e.z_score, e.area_px,
                   e.ais_mmsi, e.ais_length_m, e.ais_offset_m,
                   e.gfw_mmsi, e.gfw_length_m, e.gfw_near_mmsis, e.repeats_in_scenes
            FROM detections d
            JOIN detection_evidence e ON e.detection_id = d.id
            WHERE d.observation_id = :o AND d.class_name = 'ship' AND d.model = :m
            ORDER BY e.z_score DESC NULLS LAST
            """
        ),
        {"o": observation_id, "m": MODEL},
    ).mappings().all()

    return [dict(r) for r in rows]


@router.get("/{detection_id}/chip")
def sar_chip(detection_id: int, db: Session = Depends(get_db)):
    """Sentinel-1 image chip around one detection (cached on disk)."""
    row = db.execute(
        sa.text(
            """
            SELECT ST_X(d.location) AS lon, ST_Y(d.location) AS lat, o.file_path
            FROM detections d
            JOIN observations o ON o.observation_id = d.observation_id
            WHERE d.id = :id AND d.class_name = 'ship' AND d.model = :m
            """
        ),
        {"id": detection_id, "m": MODEL},
    ).mappings().first()

    if row is None:
        raise HTTPException(status_code=404, detail="No such SAR ship detection")

    cached = os.path.join(CHIP_DIR, f"{detection_id}.png")

    if not os.path.isfile(cached):
        try:
            png = render_chip(row["file_path"], row["lon"], row["lat"])
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=404, detail=str(exc))

        os.makedirs(CHIP_DIR, exist_ok=True)
        with open(cached, "wb") as f:
            f.write(png)

    return FileResponse(
        cached,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )