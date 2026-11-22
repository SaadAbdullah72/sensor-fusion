import hashlib
import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.observations import BBox, bbox_param
from app.database import get_db
from app.models.observation import OpticalBand
from app.services.preview import PREVIEW_DIR, render_sentinel2_crop

router = APIRouter(tags=["crops"])

CACHE_DIR = os.path.join(os.path.dirname(PREVIEW_DIR), "crop_cache")


@router.get("/observations/{observation_id}/crop")
def optical_crop(
    observation_id: int,
    bbox: Optional[BBox] = Depends(bbox_param),
    db: Session = Depends(get_db),
):
    """Sentinel-2 true-colour imagery cut to a lon/lat box, at native 10 m resolution."""
    if bbox is None:
        raise HTTPException(status_code=422, detail="A bbox is required")

    key = hashlib.md5(
        f"{observation_id}{[round(v, 6) for v in bbox]}".encode()
    ).hexdigest()[:16]
    cached = os.path.join(CACHE_DIR, f"{observation_id}_{key}.png")

    if not os.path.isfile(cached):
        bands = [
            {"band_name": b.band_name, "file_path": b.file_path}
            for b in db.query(OpticalBand).filter(
                OpticalBand.observation_id == observation_id
            )
        ]
        if not bands:
            raise HTTPException(
                status_code=404, detail="No optical bands for this observation"
            )

        try:
            png = render_sentinel2_crop(bands, tuple(bbox))
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(cached, "wb") as f:
            f.write(png)

    return FileResponse(
        cached,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )