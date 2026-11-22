# app/ingestion/nexrad.py

import re
import importlib
from datetime import datetime, timezone

from shapely.geometry import Polygon
from geoalchemy2.shape import from_shape
from pyproj import Geod

from app.ingestion.base import BaseIngestor, DuplicateObservationError
from app.models.observation import Observation, RadarScan
from app.services.preview import generate_nexrad_preview


FILENAME_PATTERN = re.compile(
    r"^([A-Z]{4})(\d{8})_(\d{6})_V\d+"
)

_GEOD = Geod(ellps="WGS84")


try:
    pyart = importlib.import_module("pyart")
    _PYART_IMPORT_ERROR = None
except ImportError as exc:
    pyart = None
    _PYART_IMPORT_ERROR = exc


def _geodesic_circle(
    lon: float,
    lat: float,
    radius_m: float,
    num_points: int = 64,
) -> Polygon:
    """
    Creates a geodesic circle around the radar station.

    The circle is used as the observation footprint.
    """
    angles = [
        360.0 * i / num_points
        for i in range(num_points)
    ]

    points = [
        _GEOD.fwd(
            lon,
            lat,
            az,
            radius_m,
        )[:2]
        for az in angles
    ]

    return Polygon(points)


class NEXRADIngestor(BaseIngestor):

    def __init__(
        self,
        sensor_id: int,
        file_path: str,
    ):
        self.sensor_id = sensor_id
        self.file_path = file_path

    def parse(self, source_path: str):
        """
        Reads a NEXRAD Level-II radar file and extracts
        the metadata required by the ingestion pipeline.
        """

        if pyart is None:
            raise ImportError(
                "Py-ART is required to ingest NEXRAD files. "
                "Install it with 'pip install arm-pyart'."
            ) from _PYART_IMPORT_ERROR

        radar = pyart.io.read_nexrad_archive(
            source_path
        )

        filename = source_path.split("/")[-1]

        match = FILENAME_PATTERN.match(
            filename
        )

        station_id = (
            match.group(1)
            if match
            else radar.metadata.get(
                "instrument_name",
                "UNKNOWN",
            )
        )

        volume_scan_id = filename

        station_lat = float(
            radar.latitude["data"][0]
        )

        station_lon = float(
            radar.longitude["data"][0]
        )

        lowest_elevation = float(
            radar.fixed_angle["data"][0]
        )

        max_range_m = float(
            radar.range["data"][-1]
        )

        cftime_dt = pyart.util.datetime_from_radar(
            radar
        )

        acquired_at = datetime(
            cftime_dt.year,
            cftime_dt.month,
            cftime_dt.day,
            cftime_dt.hour,
            cftime_dt.minute,
            cftime_dt.second,
            cftime_dt.microsecond,
            tzinfo=timezone.utc,
        )

        return {
            "station_id": station_id,
            "station_lat": station_lat,
            "station_lon": station_lon,
            "elevation_angle": lowest_elevation,
            "max_range_m": max_range_m,
            "acquired_at": acquired_at,
            "volume_scan_id": volume_scan_id,
        }

    def georeference(self, parsed_data):
        """
        Creates the geographic footprint of the radar scan.

        The footprint is represented as a geodesic circle
        centered on the radar station.
        """

        return _geodesic_circle(
            parsed_data["station_lon"],
            parsed_data["station_lat"],
            parsed_data["max_range_m"],
        )

    def save(
        self,
        parsed_data,
        footprint,
        location_name,
        db_session,
    ):
        """
        Saves the NEXRAD observation and its RadarScan record.

        A preview PNG is generated after the Observation is
        flushed so that the database-generated observation_id
        is available for the preview filename.
        """

        # ---------------------------------------------------------
        # Check for duplicate observation
        # ---------------------------------------------------------

        existing = (
            db_session.query(Observation)
            .filter(
                Observation.sensor_id == self.sensor_id,
                Observation.file_path == self.file_path,
            )
            .first()
        )

        if existing:
            raise DuplicateObservationError(
                f"Observation already exists for "
                f"sensor_id={self.sensor_id}, "
                f"file_path='{self.file_path}' "
                f"(observation_id={existing.observation_id})."
            )

        # ---------------------------------------------------------
        # Create Observation
        # ---------------------------------------------------------

        observation = Observation(
            sensor_id=self.sensor_id,
            acquired_at=parsed_data["acquired_at"],
            footprint=from_shape(
                footprint,
                srid=4326,
            ),
            resolution_m=None,
            crs="EPSG:4326",
            file_path=self.file_path,
            file_format="NEXRAD_L2",
            location_name=location_name,
        )

        db_session.add(observation)

        # Flush so SQLAlchemy generates the observation_id.
        # The ID is needed for the preview filename.
        db_session.flush()

        # ---------------------------------------------------------
        # Generate NEXRAD preview
        # ---------------------------------------------------------

        try:
            preview_path, _ = generate_nexrad_preview(
                self.file_path,
                observation.observation_id,
                parsed_data["station_lat"],
                parsed_data["station_lon"],
                parsed_data["max_range_m"],
            )

            observation.preview_path = preview_path

        except Exception as e:
            # Preview generation failure should not prevent
            # the observation itself from being saved.
            print(
                f"Preview generation failed for "
                f"observation {observation.observation_id}: {e}"
            )

        # ---------------------------------------------------------
        # Create RadarScan
        # ---------------------------------------------------------

        db_session.add(
            RadarScan(
                observation_id=observation.observation_id,
                station_id=parsed_data["station_id"],
                elevation_angle=parsed_data["elevation_angle"],
                volume_scan_id=parsed_data["volume_scan_id"],
            )
        )

        # ---------------------------------------------------------
        # Commit
        # ---------------------------------------------------------

        db_session.commit()

        return observation.observation_id