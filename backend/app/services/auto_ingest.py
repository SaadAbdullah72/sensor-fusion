import logging
import os
import time
from datetime import datetime, timezone

from app.database import SessionLocal
from app.models.observation import Observation
from app.ingestion.base import DuplicateObservationError
from app.ingestion.sentinel1 import Sentinel1Ingestor
from app.ingestion.sentinel2 import Sentinel2Ingestor
from app.ingestion.nexrad import NEXRADIngestor

logger = logging.getLogger("sensor-fusion.auto-ingest")

DATA_ROOT = "/app/data"
RETRY_COOLDOWN_S = 600  # wait before retrying a failed item

# (sensor_id, path) -> monotonic time of last failure
_failed: dict[tuple[int, str], float] = {}


def _is_safe(name, path):
    return name.endswith(".SAFE") and os.path.isdir(path)


def _is_nexrad(name, path):
    return not name.endswith("_MDM") and os.path.isfile(path)


SOURCES = [
    {"folder": "sentinel2", "sensor_id": 1, "cls": Sentinel2Ingestor,
     "arg": "safe_folder_path", "match": _is_safe},
    {"folder": "sentinel1", "sensor_id": 2, "cls": Sentinel1Ingestor,
     "arg": "safe_folder_path", "match": _is_safe},
    {"folder": "nexrad", "sensor_id": 4, "cls": NEXRADIngestor,
     "arg": "file_path", "match": _is_nexrad},
]


def _scan(db, src):
    folder = os.path.join(DATA_ROOT, src["folder"])
    if not os.path.isdir(folder):
        return

    sensor_id = src["sensor_id"]
    candidates = [
        p for n in sorted(os.listdir(folder))
        if src["match"](n, (p := os.path.join(folder, n)))
    ]
    if not candidates:
        return

    known = {
        row[0]
        for row in db.query(Observation.file_path).filter(
            Observation.sensor_id == sensor_id,
            Observation.file_path.in_(candidates),
        )
    }

    for path in candidates:
        if path in known:
            continue

        key = (sensor_id, path)
        last_fail = _failed.get(key)
        if last_fail is not None and time.monotonic() - last_fail < RETRY_COOLDOWN_S:
            continue

        logger.info("New %s item: %s", src["folder"], os.path.basename(path))
        try:
            ingestor = src["cls"](sensor_id=sensor_id, **{src["arg"]: path})
            ingestor.run(path, db)
            _failed.pop(key, None)
            logger.info("Ingested: %s", os.path.basename(path))
        except DuplicateObservationError:
            db.rollback()
        except Exception:
            db.rollback()  # keeps the session usable for the next item
            _failed[key] = time.monotonic()
            logger.exception(
                "FAILED on %s (retry in %ds)", os.path.basename(path), RETRY_COOLDOWN_S
            )


def run_auto_ingest_scan():
    """Scans watched folders for new Sentinel-2, Sentinel-1 and NEXRAD data.

    UAV and LiDAR are excluded: UAV needs a CSV path, LiDAR needs acquired_at.
    Both use their manual /ingest endpoints.
    """
    db = SessionLocal()
    try:
        for src in SOURCES:
            _scan(db, src)
    except Exception:
        logger.exception("Scan failed")
        raise
    finally:
        db.close()