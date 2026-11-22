# app/ingestion/uav_images.py
import csv
from datetime import datetime

from shapely.geometry import Polygon, Point
from geoalchemy2.shape import from_shape

from app.ingestion.base import BaseIngestor, DuplicateObservationError
from app.models.observation import Observation, UAVImage
from app.services.preview import generate_uav_preview


class UAVImageIngestor(BaseIngestor):
    def __init__(self, sensor_id: int, flight_folder_path: str):
        self.sensor_id = sensor_id
        self.flight_folder_path = flight_folder_path

    def parse(self, source_path: str):
        parsed_data = []

        with open(source_path, newline="") as f:
            reader = csv.DictReader(f)

            for row in reader:
                parsed_data.append({
                    "filename": row["filename"],
                    "latitude": float(row["lat"]),
                    "longitude": float(row["lon"]),
                    "altitude_m": float(row["height"]),
                    "omega_deg": float(row["Omega"]),
                    "kappa_deg": float(row["Kappa"]),
                    "phi1_deg": float(row["Phi1"]),
                    "phi2_deg": float(row["Phi2"]),
                    "captured_at": datetime.fromisoformat(row["date"]),
                })

        return parsed_data

    def georeference(self, parsed_data):
        lats = [
            img["latitude"]
            for img in parsed_data
        ]

        lons = [
            img["longitude"]
            for img in parsed_data
        ]

        min_lat, max_lat = min(lats), max(lats)
        min_lon, max_lon = min(lons), max(lons)

        return Polygon([
            (min_lon, min_lat),
            (max_lon, min_lat),
            (max_lon, max_lat),
            (min_lon, max_lat),
            (min_lon, min_lat),
        ])

    def save(
        self,
        parsed_data,
        footprint,
        location_name,
        db_session,
    ):
        existing = (
            db_session.query(Observation)
            .filter(
                Observation.sensor_id == self.sensor_id,
                Observation.file_path == self.flight_folder_path,
            )
            .first()
        )

        if existing:
            raise DuplicateObservationError(
                f"Observation already exists for "
                f"sensor_id={self.sensor_id}, "
                f"file_path='{self.flight_folder_path}' "
                f"(observation_id={existing.observation_id})."
            )

        acquired_at = min(
            img["captured_at"]
            for img in parsed_data
        )

        observation = Observation(
            sensor_id=self.sensor_id,
            acquired_at=acquired_at,
            footprint=from_shape(
                footprint,
                srid=4326,
            ),
            resolution_m=0.15,
            crs="EPSG:4326",
            file_path=self.flight_folder_path,
            file_format="JPEG_SET",
            location_name=location_name,
        )

        db_session.add(observation)

        # Flush so SQLAlchemy assigns observation_id
        # before generating the preview.
        db_session.flush()

        # Generate a representative UAV preview.
        #
        # This picks the image closest to the center
        # of all geotagged images in the flight.
        try:
            observation.preview_path = generate_uav_preview(
                self.flight_folder_path,
                parsed_data,
                observation.observation_id,
            )
        except Exception as e:
            print(
                f"Preview generation failed for "
                f"observation {observation.observation_id}: {e}"
            )

        # Save individual UAV image records.
        for img in parsed_data:
            point = Point(
                img["longitude"],
                img["latitude"],
            )

            db_session.add(
                UAVImage(
                    observation_id=observation.observation_id,
                    filename=img["filename"],
                    location=from_shape(
                        point,
                        srid=4326,
                    ),
                    altitude_m=img["altitude_m"],
                    omega_deg=img["omega_deg"],
                    kappa_deg=img["kappa_deg"],
                    phi1_deg=img["phi1_deg"],
                    phi2_deg=img["phi2_deg"],
                    captured_at=img["captured_at"],
                )
            )

        db_session.commit()

        return observation.observation_id