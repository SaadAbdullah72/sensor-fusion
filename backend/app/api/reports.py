from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.observations import BBox, bbox_param
from app.database import get_db
from app.services.report import build_area_report

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("/area")
def area_report(
    bbox: Optional[BBox] = Depends(bbox_param),
    db: Session = Depends(get_db),
):
    """PDF report for a bounding box."""
    if bbox is None:
        raise HTTPException(status_code=422, detail="A bbox is required")

    return Response(
        content=build_area_report(db, bbox),
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="area-report.pdf"'},
    )