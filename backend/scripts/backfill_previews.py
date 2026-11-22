"""
One-time script: generates preview PNGs for existing observations that
don't have one yet (added preview support after they were first ingested).
Run from inside the backend container: python scripts/backfill_previews.py
"""
import sys
import os
sys.path.append(os.getcwd())

from app.database import SessionLocal
from app.models.observation import Observation
from app.ingestion.sentinel2 import Sentinel2Ingestor
from app.ingestion.sentinel1 import Sentinel1Ingestor
from app.services.preview import generate_sentinel2_preview, generate_sar_preview


def backfill():
    db = SessionLocal()
    try:
        rows = db.query(Observation).filter(
            Observation.preview_path.is_(None),
            Observation.sensor_id.in_([1, 2]),  # 1=Sentinel-2, 2=Sentinel-1
        ).all()
        print(f"Found {len(rows)} observations missing preview_path.")

        for obs in rows:
            try:
                if obs.sensor_id == 1:
                    ingestor = Sentinel2Ingestor(sensor_id=1, safe_folder_path=obs.file_path)
                    parsed = ingestor.parse(obs.file_path)
                    preview_path = generate_sentinel2_preview(parsed["bands"], obs.observation_id)
                elif obs.sensor_id == 2:
                    ingestor = Sentinel1Ingestor(sensor_id=2, safe_folder_path=obs.file_path)
                    parsed = ingestor.parse(obs.file_path)
                    preview_path = generate_sar_preview(parsed["polarizations"], obs.observation_id)
                else:
                    print(f"  #{obs.observation_id}: Skipped — unknown sensor_id {obs.sensor_id}")
                    continue

                obs.preview_path = preview_path
                db.commit()
                print(f"  #{obs.observation_id}: preview generated")
            except Exception as e:
                print(f"  #{obs.observation_id}: FAILED — {e}")

    finally:
        db.close()


if __name__ == "__main__":
    backfill()