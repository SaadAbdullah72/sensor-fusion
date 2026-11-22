# app/ingestion/usgs3dep.py

import os
import re

from shapely.geometry import box
from geoalchemy2.shape import from_shape
from pyproj import Transformer
import laspy

from app.ingestion.base import (
    BaseIngestor,
    DuplicateObservationError,
)
from app.models.observation import (
    Observation,
    LidarDetail,
)
from app.services.preview import generate_lidar_preview


def _crs_label(crs) -> str:
    """
    Converts a CRS object into a readable label.

    Examples:
        EPSG:26918
        EPSG:4326
        EPSG:4979
        EPSG:26918+5703

    Falls back to the complete WKT when an EPSG code
    cannot be determined.
    """
    epsg = crs.to_epsg()

    if epsg:
        return f"EPSG:{epsg}"

    wkt = crs.to_wkt()

    codes = re.findall(
        r'ID\["EPSG",(\d+)\]',
        wkt,
    )

    if len(codes) >= 2:
        return f"EPSG:{codes[-2]}+{codes[-1]}"

    elif codes:
        return f"EPSG:{codes[0]}"

    return wkt


class USGS3DEPIngestor(BaseIngestor):

    def __init__(
        self,
        sensor_id: int,
        laz_file_path: str,
        acquired_at,
    ):
        self.sensor_id = sensor_id
        self.laz_file_path = laz_file_path
        self.acquired_at = acquired_at

    def parse(self, source_path: str):
        """
        Reads metadata from the LAS/LAZ header.

        The actual point cloud is intentionally not loaded here.
        Preview generation later reads the actual X/Y/Z points.
        """

        with laspy.open(source_path) as reader:
            header = reader.header

            crs = header.parse_crs()

            if crs is None:
                raise ValueError(
                    f"No CRS found in LAS header for "
                    f"'{source_path}'. "
                    f"Cannot georeference without a source CRS."
                )

            return {
                "mins": header.mins,
                "maxs": header.maxs,
                "point_count": header.point_count,
                "crs": crs,
            }

    def georeference(self, parsed_data):
        """
        Converts the LiDAR bounding box from its source CRS
        into WGS84 latitude/longitude coordinates.
        """

        x_min, y_min, _ = parsed_data["mins"]
        x_max, y_max, _ = parsed_data["maxs"]

        transformer = Transformer.from_crs(
            parsed_data["crs"],
            "EPSG:4326",
            always_xy=True,
        )

        lon_min, lat_min = transformer.transform(
            x_min,
            y_min,
        )

        lon_max, lat_max = transformer.transform(
            x_max,
            y_max,
        )

        return box(
            lon_min,
            lat_min,
            lon_max,
            lat_max,
        )

    def save(
        self,
        parsed_data,
        footprint,
        location_name,
        db_session,
    ):
        """
        Saves the LiDAR observation and its metadata.

        After creating the Observation record, a hillshade
        preview is generated directly from the LAZ point cloud.
        """

        # -----------------------------------------------------
        # Check for duplicate observation.
        # -----------------------------------------------------

        existing = (
            db_session.query(Observation)
            .filter(
                Observation.sensor_id == self.sensor_id,
                Observation.file_path == self.laz_file_path,
            )
            .first()
        )

        if existing:
            raise DuplicateObservationError(
                f"Observation already exists for "
                f"sensor_id={self.sensor_id}, "
                f"file_path='{self.laz_file_path}' "
                f"(observation_id={existing.observation_id})."
            )

        # -----------------------------------------------------
        # Calculate LiDAR area and point density.
        # -----------------------------------------------------

        x_min, y_min, _ = parsed_data["mins"]
        x_max, y_max, _ = parsed_data["maxs"]

        area_m2 = max(
            (x_max - x_min)
            * (y_max - y_min),
            1e-6,
        )

        point_density = (
            parsed_data["point_count"]
            / area_m2
        )

        # -----------------------------------------------------
        # Create the main observation.
        # -----------------------------------------------------

        observation = Observation(
            sensor_id=self.sensor_id,
            acquired_at=self.acquired_at,
            footprint=from_shape(
                footprint,
                srid=4326,
            ),
            resolution_m=None,
            crs=_crs_label(
                parsed_data["crs"]
            ),
            file_path=self.laz_file_path,
            file_format="LAZ",
            location_name=location_name,
        )

        db_session.add(observation)

        # Flush so SQLAlchemy assigns observation_id.
        db_session.flush()

        # -----------------------------------------------------
        # Generate LiDAR hillshade preview.
        # -----------------------------------------------------
        #
        # The preview service reads the actual LAZ point cloud,
        # creates an elevation grid, calculates terrain shading,
        # and saves a transparent PNG.
        #
        # Preview failure should NOT prevent the LiDAR metadata
        # from being saved.
        # -----------------------------------------------------

        try:
            observation.preview_path = generate_lidar_preview(
                self.laz_file_path,
                parsed_data["crs"],
                observation.observation_id,
            )

        except Exception as e:
            print(
                f"Preview generation failed for observation "
                f"{observation.observation_id}: {e}"
            )

        # -----------------------------------------------------
        # Save LiDAR-specific metadata.
        # -----------------------------------------------------

        db_session.add(
            LidarDetail(
                observation_id=observation.observation_id,
                point_density=point_density,
                point_cloud_path=self.laz_file_path,
                dem_path=None,
            )
        )

        # -----------------------------------------------------
        # Commit everything.
        # -----------------------------------------------------

        db_session.commit()

        return observation.observation_id