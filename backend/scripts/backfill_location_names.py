import sys
from pathlib import Path
from typing import cast, Any

# Ensure backend/ is in sys.path BEFORE importing app modules
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from geoalchemy2 import WKBElement
from geoalchemy2.shape import to_shape

from app.database import SessionLocal
from app.models.observation import Observation
from app.services.geocoding import reverse_geocode


def backfill():
    db = SessionLocal()
    try:
        rows = db.query(Observation).filter(Observation.location_name.is_(None)).all()
        print(f"Found {len(rows)} observations to backfill.")

        for obs in rows:
            centroid = to_shape(cast(WKBElement, obs.footprint)).centroid
            name = reverse_geocode(centroid.y, centroid.x)  # (lat, lon)

            if name:
                cast(Any, obs).location_name = name
                db.commit()
                print(f"#{obs.observation_id}: {name}")
            else:
                print(f"#{obs.observation_id}: geocoding failed, left as NULL")
    finally:
        db.close()


if __name__ == "__main__":
    backfill()