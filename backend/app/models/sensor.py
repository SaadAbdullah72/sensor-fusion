# sensor.py
from sqlalchemy import Column, Integer, String, Text, DateTime, func
from app.database import Base

class Sensor(Base):
    __tablename__ = "sensors"

    sensor_id = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False)
    sensor_type = Column(String(50), nullable=False)
    platform = Column(String(100))
    description = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())