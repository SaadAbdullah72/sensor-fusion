# app/ingestion/sentinel2.py

import os
import xml.etree.ElementTree as ET
from datetime import datetime

import rasterio
from rasterio.warp import transform_bounds
from shapely.geometry import Polygon, box
from geoalchemy2.shape import from_shape

from app.ingestion.base import BaseIngestor, DuplicateObservationError
from app.models.observation import Observation, OpticalBand
from app.services.preview import (
    generate_sentinel2_preview,
    generate_ndvi_preview,
)


BAND_SPECS = {
    "B01": {"resolution": "60m", "wavelength_nm": 443},
    "B02": {"resolution": "10m", "wavelength_nm": 490},
    "B03": {"resolution": "10m", "wavelength_nm": 560},
    "B04": {"resolution": "10m", "wavelength_nm": 665},
    "B05": {"resolution": "20m", "wavelength_nm": 705},
    "B06": {"resolution": "20m", "wavelength_nm": 740},
    "B07": {"resolution": "20m", "wavelength_nm": 783},
    "B08": {"resolution": "10m", "wavelength_nm": 842},
    "B8A": {"resolution": "20m", "wavelength_nm": 865},
    "B09": {"resolution": "60m", "wavelength_nm": 945},
    "B11": {"resolution": "20m", "wavelength_nm": 1610},
    "B12": {"resolution": "20m", "wavelength_nm": 2190},
}


def _find_tag(root: ET.Element, tag_name: str):
    for elem in root.iter():
        if elem.tag.endswith(tag_name):
            return elem
    return None


class Sentinel2Ingestor(BaseIngestor):
    def __init__(self, sensor_id: int, safe_folder_path: str):
        self.sensor_id = sensor_id
        self.safe_folder_path = safe_folder_path

    def parse(self, source_path: str):
        xml_path = os.path.join(
            source_path,
            "MTD_MSIL2A.xml",
        )

        tree = ET.parse(xml_path)
        root = tree.getroot()

        sensing_time_elem = _find_tag(
            root,
            "PRODUCT_START_TIME",
        )

        cloud_cover_elem = _find_tag(
            root,
            "Cloud_Coverage_Assessment",
        )

        if (
            sensing_time_elem is None
            or not sensing_time_elem.text
        ):
            raise ValueError(
                "Missing or empty 'PRODUCT_START_TIME' in XML metadata."
            )

        acquired_at = datetime.fromisoformat(
            sensing_time_elem.text.replace(
                "Z",
                "+00:00",
            )
        )

        cloud_cover = (
            float(cloud_cover_elem.text)
            if (
                cloud_cover_elem is not None
                and cloud_cover_elem.text is not None
            )
            else None
        )

        granule_dir = os.path.join(
            source_path,
            "GRANULE",
        )

        granule_name = os.listdir(
            granule_dir
        )[0]

        img_data_dir = os.path.join(
            granule_dir,
            granule_name,
            "IMG_DATA",
        )

        r10m_dir = os.path.join(
            img_data_dir,
            "R10m",
        )

        sample_file = next(
            f
            for f in os.listdir(r10m_dir)
            if f.endswith("_B02_10m.jp2")
        )

        tile_prefix = sample_file.replace(
            "_B02_10m.jp2",
            "",
        )

        bands = []

        for band_name, spec in BAND_SPECS.items():
            res_folder = f"R{spec['resolution']}"

            filename = (
                f"{tile_prefix}_{band_name}_{spec['resolution']}.jp2"
            )

            file_path = os.path.join(
                img_data_dir,
                res_folder,
                filename,
            )

            if os.path.exists(file_path):
                bands.append({
                    "band_name": band_name,
                    "wavelength_nm": spec["wavelength_nm"],
                    "file_path": file_path,
                })

        return {
            "acquired_at": acquired_at,
            "cloud_cover": cloud_cover,
            "bands": bands,
        }

    def georeference(self, parsed_data):
        reference_band_path = (
            parsed_data["bands"][0]["file_path"]
        )

        with rasterio.open(reference_band_path) as src:
            native_crs = src.crs
            native_bounds = src.bounds

        lon_min, lat_min, lon_max, lat_max = transform_bounds(
            native_crs,
            "EPSG:4326",
            native_bounds.left,
            native_bounds.bottom,
            native_bounds.right,
            native_bounds.top,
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
        existing = db_session.query(
            Observation
        ).filter(
            Observation.sensor_id == self.sensor_id,
            Observation.file_path == self.safe_folder_path,
        ).first()

        if existing:
            raise DuplicateObservationError(
                f"Observation already exists for sensor_id={self.sensor_id}, "
                f"file_path='{self.safe_folder_path}' "
                f"(observation_id={existing.observation_id})."
            )

        observation = Observation(
            sensor_id=self.sensor_id,
            acquired_at=parsed_data["acquired_at"],
            footprint=from_shape(
                footprint,
                srid=4326,
            ),
            resolution_m=10,
            crs="EPSG:4326",
            file_path=self.safe_folder_path,
            file_format="SAFE",
            location_name=location_name,
        )

        db_session.add(observation)

        # Flush first so observation_id is available.
        db_session.flush()

        # ---------------------------------------------------------
        # Generate the normal Sentinel-2 true-color preview.
        # ---------------------------------------------------------

        try:
            # type: ignore[assignment, arg-type]
            observation.preview_path = generate_sentinel2_preview(  # type: ignore
                parsed_data["bands"],
                observation.observation_id,
            )
        except Exception as e:
            print(
                f"Preview generation failed for observation "
                f"{observation.observation_id}: {e}"
            )

        # ---------------------------------------------------------
        # Generate the NDVI preview.
        #
        # This is stored as:
        #
        #     ndvi_<observation_id>.png
        #
        # It does not require a database column.
        # ---------------------------------------------------------

        try:
            generate_ndvi_preview(
                parsed_data["bands"],
                observation.observation_id,
            )
        except Exception as e:
            print(
                f"NDVI generation failed for observation "
                f"{observation.observation_id}: {e}"
            )

        # ---------------------------------------------------------
        # Save all Sentinel-2 optical bands.
        # ---------------------------------------------------------

        for band in parsed_data["bands"]:
            db_session.add(
                OpticalBand(
                    observation_id=observation.observation_id,
                    band_name=band["band_name"],
                    wavelength_nm=band["wavelength_nm"],
                    file_path=band["file_path"],
                )
            )

        db_session.commit()

        return observation.observation_id