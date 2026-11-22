import io
import os
import math
from collections import Counter
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from PIL import Image, ImageDraw
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.observations import BBox, bbox_param
from app.database import get_db
from app.models.detection import Detection
from app.models.observation import Observation, UAVImage
from app.services.detection_style import color_for
from app.services.detection_crops import crop_detection as _crop
router = APIRouter(prefix="/detections", tags=["detections"])


@router.get("")
def list_detections(
    min_conf: float = Query(0.0, ge=0, le=1),
    bbox: Optional[BBox] = Depends(bbox_param),
    db: Session = Depends(get_db),
):
    """Individual detections, class summary and map extent."""
    query = (
        db.query(
            Detection.id,
            Detection.class_name,
            Detection.confidence,
            func.ST_Y(Detection.location),
            func.ST_X(Detection.location),
            Detection.observation_id,
            UAVImage.filename,
        )
        .outerjoin(UAVImage, Detection.uav_image_id == UAVImage.id)
        .filter(Detection.confidence >= min_conf)
    )

    if bbox is not None:
        query = query.filter(
            func.ST_Intersects(Detection.location, func.ST_MakeEnvelope(*bbox, 4326))
        )

    items = [
        {
            "id": id_,
            "class_name": cls,
            "confidence": round(float(conf), 2),
            "lat": float(lat),
            "lon": float(lon),
            "observation_id": obs_id,
            "filename": filename,
            "color": color_for(cls),
        }
        for id_, cls, conf, lat, lon, obs_id, filename in query.all()
    ]

    classes = [
        {"name": name, "count": n, "color": color_for(name)}
        for name, n in Counter(i["class_name"] for i in items).most_common()
    ]

    extent = None
    if items:
        lats = [i["lat"] for i in items]
        lons = [i["lon"] for i in items]
        extent = [[min(lats), min(lons)], [max(lats), max(lons)]]

    return {"classes": classes, "extent": extent, "items": items}



def _jpeg(image) -> Response:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    return Response(
        content=buffer.getvalue(),
        media_type="image/jpeg",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/{detection_id}/crop")
def detection_crop(
    detection_id: int,
    size: int = Query(240, ge=64, le=800),
    db: Session = Depends(get_db),
):
    """The source photo cropped around one detection, with its box drawn."""
    row = (
        db.query(Detection.bbox_px, UAVImage.filename, Observation.file_path)
        .join(Observation, Detection.observation_id == Observation.observation_id)
        .outerjoin(UAVImage, Detection.uav_image_id == UAVImage.id)
        .filter(Detection.id == detection_id)
        .first()
    )

    crop = _crop(row, size) if row else None
    if crop is None:
        raise HTTPException(status_code=404, detail="No source photo for this detection")

    return _jpeg(crop)


@router.get("/sheet")
def detection_sheet(
    class_name: str = "person",
    min_conf: float = Query(0.0, ge=0, le=1),
    limit: int = Query(30, ge=6, le=60),
    db: Session = Depends(get_db),
):
    """Random sample of one class as a contact sheet, for judging precision by eye."""
    rows = (
        db.query(
            Detection.id,
            Detection.confidence,
            Detection.bbox_px,
            UAVImage.filename,
            Observation.file_path,
        )
        .join(Observation, Detection.observation_id == Observation.observation_id)
        .outerjoin(UAVImage, Detection.uav_image_id == UAVImage.id)
        .filter(Detection.class_name == class_name, Detection.confidence >= min_conf)
        .order_by(func.random())
        .limit(limit)
        .all()
    )

    if not rows:
        raise HTTPException(status_code=404, detail="No detections match")

    cell, cols = 200, 6
    sheet = Image.new(
        "RGB", (cols * cell, math.ceil(len(rows) / cols) * cell), (27, 33, 43)
    )
    draw = ImageDraw.Draw(sheet)

    for i, row in enumerate(rows):
        crop = _crop(row, cell)
        if crop is None:
            continue

        x, y = (i % cols) * cell, (i // cols) * cell
        sheet.paste(crop, (x, y))
        draw.rectangle((x, y, x + 86, y + 14), fill=(0, 0, 0))
        draw.text((x + 3, y + 2), f"#{row.id}  {row.confidence:.2f}", fill=(255, 255, 255))

    return _jpeg(sheet)
