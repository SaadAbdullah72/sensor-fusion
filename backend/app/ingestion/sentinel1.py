# app/ingestion/sentinel1.py
import os
import re
from datetime import datetime, timezone

from shapely.geometry import Polygon
from geoalchemy2.shape import from_shape

from app.ingestion.base import BaseIngestor, DuplicateObservationError
from app.models.observation import Observation, SARDetail
from app.services.preview import generate_sar_preview


def _extract_manifest_fields(manifest_path: str):
    with open(manifest_path) as f:
        content = f.read()

    start_match = re.search(r"<safe:startTime>([^<]+)</safe:startTime>", content)
    coords_match = re.search(r"<gml:coordinates>([^<]+)</gml:coordinates>", content)
    pass_match = re.search(r"<s1:pass>([^<]+)</s1:pass>", content)

    if not start_match or not start_match.group(1):
        raise ValueError("Missing or invalid '<safe:startTime>' in manifest.safe")

    if not coords_match or not coords_match.group(1):
        raise ValueError("Missing or invalid '<gml:coordinates>' in manifest.safe")

    acquired_at = datetime.fromisoformat(start_match.group(1)).replace(tzinfo=timezone.utc)
    orbit_direction = pass_match.group(1).strip().lower() if pass_match else None

    coord_pairs = coords_match.group(1).strip().split(" ")
    points = []
    for pair in coord_pairs:
        lat_str, lon_str = pair.split(",")
        points.append((float(lon_str), float(lat_str)))

    footprint = Polygon(points)

    return {
        "acquired_at": acquired_at,
        "orbit_direction": orbit_direction,
        "footprint": footprint,
    }


class Sentinel1Ingestor(BaseIngestor):
    def __init__(self, sensor_id: int, safe_folder_path: str):
        self.sensor_id = sensor_id
        self.safe_folder_path = safe_folder_path

    def parse(self, source_path: str):
        manifest_path = os.path.join(source_path, "manifest.safe")
        manifest_fields = _extract_manifest_fields(manifest_path)

        measurement_dir = os.path.join(source_path, "measurement")
        polarizations = []
        for filename in os.listdir(measurement_dir):
            if filename.endswith(".tiff"):
                match = re.search(r"grd-(vv|vh|hh|hv)-", filename, re.IGNORECASE)
                pol = match.group(1).upper() if match else "UNKNOWN"
                polarizations.append({
                    "polarization": pol,
                    "file_path": os.path.join(measurement_dir, filename),
                })

        return {**manifest_fields, "polarizations": polarizations}

    def georeference(self, parsed_data):
        return parsed_data["footprint"]

    def save(self, parsed_data, footprint, location_name, db_session):
        existing = db_session.query(Observation).filter(
            Observation.sensor_id == self.sensor_id,
            Observation.file_path == self.safe_folder_path,
        ).first()

        if existing:
            raise DuplicateObservationError(
                f"Observation already exists for sensor_id={self.sensor_id}, "
                f"file_path='{self.safe_folder_path}' (observation_id={existing.observation_id})."
            )

        observation = Observation(
            sensor_id=self.sensor_id,
            acquired_at=parsed_data["acquired_at"],
            footprint=from_shape(footprint, srid=4326),
            resolution_m=10,
            crs="EPSG:4326",
            file_path=self.safe_folder_path,
            file_format="SAFE",
            location_name=location_name,
        )
        db_session.add(observation)
        db_session.flush()

        try:
            observation.preview_path = generate_sar_preview(
                parsed_data["polarizations"], observation.observation_id
            )
        except Exception as e:
            print(f"Preview generation failed for observation {observation.observation_id}: {e}")

        pols = ", ".join(p["polarization"] for p in parsed_data["polarizations"])
        db_session.add(SARDetail(
            observation_id=observation.observation_id,
            polarization=pols,
            orbit_direction=parsed_data["orbit_direction"],
            incidence_angle=None,
        ))

        db_session.commit()
        return observation.observation_id