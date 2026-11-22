# backend/scripts/backfill_ndvi.py
import sys, os
sys.path.append(os.getcwd())

from app.database import SessionLocal
from app.models.observation import Observation
from app.ingestion.sentinel2 import Sentinel2Ingestor
from app.services.preview import generate_ndvi_preview

def backfill():
    db = SessionLocal()
    try:
        rows = db.query(Observation).filter(Observation.sensor_id == 1).all()
        print(f"Found {len(rows)} Sentinel-2 observations.")
        for obs in rows:
            try:
                ingestor = Sentinel2Ingestor(sensor_id=1, safe_folder_path=obs.file_path)
                parsed = ingestor.parse(obs.file_path)
                generate_ndvi_preview(parsed["bands"], obs.observation_id)
                print(f"  #{obs.observation_id}: NDVI generated")
            except Exception as e:
                print(f"  #{obs.observation_id}: FAILED — {e}")
    finally:
        db.close()

if __name__ == "__main__":
    backfill()