from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, func
from geoalchemy2 import Geometry
from app.database import Base

class FusedProduct(Base):
    __tablename__ = "fused_products"

    product_id = Column(Integer, primary_key=True)
    name = Column(String(150))
    product_type = Column(String(50))
    footprint = Column(Geometry(geometry_type="POLYGON", srid=4326), nullable=False)
    time_range_start = Column(DateTime(timezone=True))
    time_range_end = Column(DateTime(timezone=True))
    file_path = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class FusionSource(Base):
    __tablename__ = "fusion_sources"

    product_id = Column(Integer, ForeignKey("fused_products.product_id", ondelete="CASCADE"), primary_key=True)
    observation_id = Column(Integer, ForeignKey("observations.observation_id", ondelete="CASCADE"), primary_key=True)