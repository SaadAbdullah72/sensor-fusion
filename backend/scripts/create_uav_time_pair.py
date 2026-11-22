# backend/scripts/create_uav_time_pair.py

"""
One-time script: creates two observation rows from the same UAV flight,
using the earliest- and latest-captured photos, to demonstrate the swipe
tool with a real (if short) time gap when only one flight dataset exists.
"""

import sys
import os
from datetime import datetime
from typing import cast

# Ensure the backend package is importable when this script is run directly.
sys.path.insert(
    0,
    os.path.dirname(
        os.path.dirname(
            os.path.abspath(__file__)
        )
    ),
)

from app.database import SessionLocal
from app.models.observation import Observation
from app.ingestion.uav_images import UAVImageIngestor  # pyright: ignore[reportMissingImports]
from app.services.preview import generate_uav_preview_by_time  # pyright: ignore[reportAttributeAccessIssue]
from geoalchemy2.shape import from_shape


# ---------------------------------------------------------
# Configuration
# ---------------------------------------------------------

FLIGHT_FOLDER = "/app/data/03/drone"
CSV_PATH = "/app/data/03/03.csv"
SENSOR_ID = 5


def create_pair():
    """
    Creates two Observation records for the same UAV flight:

        1. earliest captured image
        2. latest captured image

    Each observation gets:

        - its own file_path
        - its own preview
        - the actual captured_at timestamp of the selected image

    The selected image timestamp is determined BEFORE the database
    observation is flushed so that the observations.acquired_at NOT NULL
    constraint is satisfied.
    """

    db = SessionLocal()

    try:
        # -------------------------------------------------
        # Parse UAV flight data
        # -------------------------------------------------

        ingestor = UAVImageIngestor(
            sensor_id=SENSOR_ID,
            flight_folder_path=FLIGHT_FOLDER,
        )

        parsed_images = ingestor.parse(CSV_PATH)

        if not parsed_images:
            raise ValueError(
                "No UAV images were parsed from the CSV."
            )

        # -------------------------------------------------
        # Calculate the flight footprint
        # -------------------------------------------------

        footprint = ingestor.georeference(
            parsed_images
        )

        # -------------------------------------------------
        # Create earliest and latest observations
        # -------------------------------------------------

        for pick, tag in [
            ("earliest", "early"),
            ("latest", "late"),
        ]:

            print(
                f"\nProcessing {tag} UAV observation "
                f"using {pick} captured image..."
            )

            # -------------------------------------------------
            # Check whether this observation already exists.
            # -------------------------------------------------

            file_path = f"{FLIGHT_FOLDER}#{tag}"

            existing = (
                db.query(Observation)
                .filter(
                    Observation.sensor_id == SENSOR_ID,
                    Observation.file_path == file_path,
                )
                .first()
            )

            if existing:
                print(
                    f"{tag}: already exists as "
                    f"#{existing.observation_id}, skipping"
                )
                continue

            # -------------------------------------------------
            # IMPORTANT:
            #
            # We need captured_at BEFORE creating the
            # Observation because acquired_at is NOT NULL.
            #
            # Therefore, determine which image will be selected
            # first.
            # -------------------------------------------------

            timed_images = [
                img
                for img in parsed_images
                if img.get("captured_at") is not None
            ]

            if not timed_images:
                raise ValueError(
                    "No UAV images contain captured_at timestamps."
                )

            sorted_images = sorted(
                timed_images,
                key=lambda img: img["captured_at"],
            )

            if pick == "earliest":
                chosen = sorted_images[0]
            elif pick == "latest":
                chosen = sorted_images[-1]
            else:
                raise ValueError(
                    f"Invalid pick value: {pick}"
                )

            captured_at = chosen["captured_at"]
            chosen_filename = chosen["filename"]

            print(
                f"Selected {pick} image: "
                f"{chosen_filename}"
            )

            print(
                f"Captured at: "
                f"{captured_at}"
            )

            # -------------------------------------------------
            # Create the database observation.
            #
            # acquired_at MUST be supplied here.
            # -------------------------------------------------

            observation = Observation(
                sensor_id=SENSOR_ID,

                # FIX:
                # Previously this was None and was assigned only
                # after db.flush(). PostgreSQL rejected the INSERT
                # because observations.acquired_at is NOT NULL.
                acquired_at=captured_at,

                footprint=from_shape(
                    footprint,
                    srid=4326,
                ),

                resolution_m=0.15,

                crs="EPSG:4326",

                file_path=file_path,

                file_format="JPEG_SET",

                location_name=None,
            )

            db.add(observation)

            # -------------------------------------------------
            # Flush so SQLAlchemy obtains the observation ID.
            # -------------------------------------------------

            db.flush()

            print(
                f"Created database observation "
                f"#{observation.observation_id}"
            )

            # -------------------------------------------------
            # Generate preview using the same selected image.
            # -------------------------------------------------

            preview_path, preview_captured_at = (
                generate_uav_preview_by_time(
                    FLIGHT_FOLDER,
                    parsed_images,
                    observation.observation_id,
                    pick=pick,
                )
            )

            # -------------------------------------------------
            # Store generated preview path.
            # -------------------------------------------------

            observation.preview_path = preview_path

            # -------------------------------------------------
            # Keep acquired_at synchronized with the timestamp
            # returned by the preview generator.
            #
            # Normally this will be identical to captured_at.
            # -------------------------------------------------

            setattr(
                observation,
                "acquired_at",
                cast(datetime, preview_captured_at),
            )

            # -------------------------------------------------
            # Commit this observation.
            # -------------------------------------------------

            db.commit()

            print(
                f"{tag}: created observation "
                f"#{observation.observation_id}, "
                f"acquired_at={observation.acquired_at}, "
                f"preview={observation.preview_path}"
            )

    except Exception:
        # Roll back any partially-created database transaction
        # if something fails.
        db.rollback()
        raise

    finally:
        db.close()


if __name__ == "__main__":
    create_pair()