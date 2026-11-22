# app/models/observation.py
from typing import Optional
from sqlalchemy import Column, Integer, String, Text, Numeric, DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column
from geoalchemy2 import Geometry
from app.database import Base
import sqlalchemy as sa


class Observation(Base):
    __tablename__ = "observations"

    __table_args__ = (
        sa.UniqueConstraint(
            "sensor_id",
            "file_path",
            name="uq_observations_sensor_filepath"
        ),
        sa.Index("idx_observations_sensor_id", "sensor_id"),
        sa.Index("idx_observations_acquired_at", "acquired_at"),
    )

    observation_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sensor_id: Mapped[int] = mapped_column(Integer, ForeignKey("sensors.sensor_id"), nullable=False)
    acquired_at = Column(DateTime(timezone=True), nullable=False)

    footprint = Column(
        Geometry(geometry_type="POLYGON", srid=4326),
        nullable=False
    )

    resolution_m = Column(Numeric)
    crs: Mapped[Optional[str]] = mapped_column(Text)
    location_name: Mapped[Optional[str]] = mapped_column(Text)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    preview_path: Mapped[Optional[str]] = mapped_column(Text)
    file_format: Mapped[Optional[str]] = mapped_column(String(30))
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class UAVImage(Base):
    __tablename__ = "uav_images"

    id = Column(Integer, primary_key=True)
    observation_id = Column(
        Integer,
        ForeignKey("observations.observation_id", ondelete="CASCADE"),
        nullable=False
    )
    filename = Column(String(255), nullable=False)
    location = Column(
        Geometry(geometry_type="POINT", srid=4326),
        nullable=False
    )
    omega_deg = Column(Numeric)
    kappa_deg = Column(Numeric)
    phi1_deg = Column(Numeric)
    phi2_deg = Column(Numeric)
    captured_at = Column(DateTime(timezone=True))
    altitude_m = Column(Numeric)


class OpticalBand(Base):
    __tablename__ = "optical_bands"

    id = Column(Integer, primary_key=True)
    observation_id = Column(
        Integer,
        ForeignKey("observations.observation_id", ondelete="CASCADE"),
        nullable=False
    )
    band_name = Column(String(20), nullable=False)
    wavelength_nm = Column(Numeric)
    file_path = Column(Text, nullable=False)


class SARDetail(Base):
    __tablename__ = "sar_details"

    observation_id = Column(
        Integer,
        ForeignKey("observations.observation_id", ondelete="CASCADE"),
        primary_key=True
    )
    polarization = Column(String(10))
    orbit_direction = Column(String(20))
    incidence_angle = Column(Numeric)


class LidarDetail(Base):
    __tablename__ = "lidar_details"

    observation_id = Column(
        Integer,
        ForeignKey("observations.observation_id", ondelete="CASCADE"),
        primary_key=True
    )
    point_density = Column(Numeric)
    point_cloud_path = Column(Text)
    dem_path = Column(Text)


class RadarScan(Base):
    __tablename__ = "radar_scans"

    observation_id = Column(
        Integer,
        ForeignKey("observations.observation_id", ondelete="CASCADE"),
        primary_key=True
    )
    station_id = Column(String(10))
    elevation_angle = Column(Numeric)
    volume_scan_id = Column(String(50))