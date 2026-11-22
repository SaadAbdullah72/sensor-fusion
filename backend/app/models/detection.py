from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, String, func
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.types import UserDefinedType

from app.database import Base


class Geometry(UserDefinedType):
    def __init__(self, geometry_type, srid):
        self.geometry_type = geometry_type
        self.srid = srid

    def get_col_spec(self, **kwargs):
        return f"geometry({self.geometry_type},{self.srid})"


class Detection(Base):
    __tablename__ = "detections"

    id = Column(Integer, primary_key=True)
    observation_id = Column(
        Integer,
        ForeignKey("observations.observation_id", ondelete="CASCADE"),
        nullable=False,
    )
    uav_image_id = Column(Integer, ForeignKey("uav_images.id", ondelete="SET NULL"))
    class_name = Column(String(50), nullable=False)
    confidence = Column(Float, nullable=False)
    location = Column(Geometry(geometry_type="POINT", srid=4326), nullable=False)
    bbox_px = Column(ARRAY(Integer))
    model = Column(String(50))
    created_at = Column(DateTime(timezone=True), server_default=func.now())