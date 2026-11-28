
# app/main.py
import logging
import importlib
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, HTTPException # pyright: ignore[reportMissingImports]
from fastapi.middleware.cors import CORSMiddleware # pyright: ignore[reportMissingImports]
from fastapi.staticfiles import StaticFiles # pyright: ignore[reportMissingImports]
from sqlalchemy.orm import Session # pyright: ignore[reportMissingImports]

from app.api import (
    crops, detections, heatmap, lidar_buildings, observations, reports, sar_ships,
)
from app.database import get_db
from app.fetchers.usgs3dep import download_file
from app.ingestion.base import DuplicateObservationError
from app.ingestion.nexrad import NEXRADIngestor
from app.ingestion.sentinel1 import Sentinel1Ingestor
from app.ingestion.sentinel2 import Sentinel2Ingestor
from app.ingestion.uav_images import UAVImageIngestor
from app.ingestion.usgs3dep import USGS3DEPIngestor
from app.ingestion.uav_exif import ExifUAVIngestor
from app.logging_config import setup_logging
from app.services.auto_ingest import DATA_ROOT, run_auto_ingest_scan
from app.services.preview import PREVIEW_DIR

setup_logging()
logger = logging.getLogger("sensor-fusion")


# ---------------------------------------------------------
# APScheduler
# ---------------------------------------------------------

try:
    scheduler_module = importlib.import_module(
        "apscheduler.schedulers.background"
    )
    events_module = importlib.import_module("apscheduler.events")
    BackgroundScheduler = scheduler_module.BackgroundScheduler
    SCHEDULER_EVENT_MASK = (
        events_module.EVENT_JOB_EXECUTED
        | events_module.EVENT_JOB_ERROR
        | events_module.EVENT_JOB_MISSED
    )
    scheduler = BackgroundScheduler(timezone="UTC")
except ImportError:
    scheduler = None
    SCHEDULER_EVENT_MASK = 0
    logger.warning(
        "APScheduler is unavailable; automatic ingestion scheduling is disabled."
    )


# ---------------------------------------------------------
# Scheduler job listener
# ---------------------------------------------------------

def scheduler_job_listener(event):
    """
    Listen for APScheduler job execution events.

    This reports whether the automatic ingestion job:
        - executed successfully
        - failed with an exception
        - missed its scheduled execution
    """

    if event.exception:

        logger.error(
            "[auto-ingest] Job failed: %s",
            event.job_id,
            exc_info=event.exception,
        )

    else:

        logger.info(
            "[auto-ingest] Job executed successfully: %s",
            event.job_id,
        )


# ---------------------------------------------------------
# Scheduler helper
# ---------------------------------------------------------

def start_scheduler():
    """
    Start the automatic ingestion scheduler.

    The scheduler runs run_auto_ingest_scan() every 30 seconds.
    """

    logger.info(
        "[auto-ingest] Starting scheduler..."
    )

    if scheduler is None:
        logger.warning(
            "[auto-ingest] Scheduler unavailable; skipping startup."
        )
        return

    try:

        # Register APScheduler event listener

        scheduler.add_listener(
            scheduler_job_listener,
            SCHEDULER_EVENT_MASK,
        )

        logger.info(
            "[auto-ingest] APScheduler job listener registered."
        )

        # Remove an existing job if one already exists.
        # This protects against duplicate jobs during development reloads.

        existing_job = scheduler.get_job(
            "auto_ingest"
        )

        if existing_job is not None:

            logger.info(
                "[auto-ingest] Existing auto-ingest job found. "
                "Removing it before registering a new one."
            )

            scheduler.remove_job(
                "auto_ingest"
            )

        # Add automatic ingestion job

        scheduler.add_job(
            run_auto_ingest_scan,
            trigger="interval",
            seconds=30,
            id="auto_ingest",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )

        logger.info(
            "[auto-ingest] Automatic ingestion job registered."
        )

        # Start scheduler if it is not already running

        if not scheduler.running:

            scheduler.start()

        # Verify scheduler

        job = scheduler.get_job(
            "auto_ingest"
        )

        logger.info(
            "[auto-ingest] Scheduler started successfully."
        )

        logger.info(
            "[auto-ingest] Scheduler running: %s",
            scheduler.running
        )

        logger.info(
            "[auto-ingest] Scheduler state: %s",
            scheduler.state
        )

        if job is not None:

            logger.info(
                "[auto-ingest] Job registered: %s",
                job.id
            )

            logger.info(
                "[auto-ingest] Next scan: %s",
                job.next_run_time
            )

        logger.info(
            "[auto-ingest] Automatic scan interval: 30 seconds"
        )

    except Exception:

        logger.exception(
            "[auto-ingest] Failed to start scheduler."
        )


# ---------------------------------------------------------
# Scheduler shutdown helper
# ---------------------------------------------------------

def stop_scheduler():
    """
    Safely stop the automatic ingestion scheduler.
    """

    logger.info(
        "[auto-ingest] Stopping scheduler..."
    )

    if scheduler is None:
        return

    try:

        if scheduler.running:

            scheduler.shutdown(
                wait=False
            )

            logger.info(
                "[auto-ingest] Scheduler stopped."
            )

        else:

            logger.info(
                "[auto-ingest] Scheduler was not running."
            )

    except Exception:

        logger.exception(
            "[auto-ingest] Error while shutting down scheduler."
        )


# ---------------------------------------------------------
# FastAPI lifespan
# ---------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):

    """
    FastAPI application lifespan.

    Startup:
        - Start APScheduler.

    Shutdown:
        - Stop APScheduler.
    """

    # STARTUP

    logger.info(
        "[auto-ingest] FastAPI startup detected."
    )

    start_scheduler()

    try:

        yield

    finally:

        # SHUTDOWN

        logger.info(
            "[auto-ingest] FastAPI shutdown detected."
        )

        stop_scheduler()


# ---------------------------------------------------------
# FastAPI application
# ---------------------------------------------------------

app = FastAPI(
    title="Sensor Fusion API",
    lifespan=lifespan
)


# ---------------------------------------------------------
# Serve generated PNG preview files
# ---------------------------------------------------------

os.makedirs(PREVIEW_DIR, exist_ok=True)

app.mount(
    "/previews",
    StaticFiles(directory=PREVIEW_DIR),
    name="previews"
)


# ---------------------------------------------------------
# API routers
# ---------------------------------------------------------

app.include_router(
    observations.router
)
app.include_router(heatmap.router)

app.include_router(reports.router)
app.include_router(detections.router)
app.include_router(crops.router)
app.include_router(sar_ships.router)
app.include_router(lidar_buildings.router)
# ---------------------------------------------------------
# CORS
# ---------------------------------------------------------

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:8081",
        "http://localhost:19006",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------
# Scheduler status endpoint
# ---------------------------------------------------------

@app.get("/scheduler/status")
def scheduler_status():

    """
    Returns the current APScheduler status.

    This is useful for checking the scheduler without
    creating a separate Python process.
    """

    if scheduler is None:
        return {
            "running": False,
            "state": "unavailable",
            "jobs": [],
        }

    jobs = []

    for job in scheduler.get_jobs():

        jobs.append(
            {
                "id": job.id,
                "name": job.name,
                "next_run_time": (
                    job.next_run_time.isoformat()
                    if job.next_run_time
                    else None
                ),
            }
        )

    return {
        "running": scheduler.running,
        "state": scheduler.state,
        "jobs": jobs,
    }


# ---------------------------------------------------------
# Safe data path validation
# ---------------------------------------------------------

def safe_data_path(path: str) -> str:
    """
    Resolves a user-supplied path and requires it to be inside DATA_ROOT.
    """

    root = os.path.realpath(DATA_ROOT)
    resolved = os.path.realpath(path)

    if os.path.commonpath([resolved, root]) != root:
        raise HTTPException(
            status_code=400,
            detail=f"Path must be inside {DATA_ROOT}",
        )

    if not os.path.exists(resolved):
        raise HTTPException(
            status_code=404,
            detail=f"Not found: {path}"
        )

    return resolved


# ---------------------------------------------------------
# Shared ingestion helper
# ---------------------------------------------------------

def run_ingestion(
    ingestor,
    source_path: str,
    db: Session
):

    try:

        return ingestor.run(
            source_path,
            db
        )

    except DuplicateObservationError as e:

        raise HTTPException(
            status_code=409,
            detail=str(e)
        )

    except FileNotFoundError as e:

        raise HTTPException(
            status_code=404,
            detail=f"Source file not found: {e}"
        )

    except ValueError as e:

        raise HTTPException(
            status_code=422,
            detail=(
                "Invalid or malformed source data: "
                f"{e}"
            )
        )

    except Exception as e:

        raise HTTPException(
            status_code=500,
            detail=(
                "Ingestion failed: "
                f"{type(e).__name__}: {e}"
            )
        )


# ---------------------------------------------------------
# Shared file download helper
# ---------------------------------------------------------

def run_fetch(
    url: str,
    dest_dir: str
) -> str:

    """
    Runs download_file with consistent error handling
    for network/validation failures.
    """

    try:

        return download_file(
            url,
            dest_dir
        )

    except ValueError as e:

        raise HTTPException(
            status_code=502,
            detail=str(e)
        )

    except Exception as e:

        raise HTTPException(
            status_code=502,
            detail=(
                f"Failed to download file: {e}"
            )
        )


# ---------------------------------------------------------
# Root
# ---------------------------------------------------------

@app.get("/")
def root():

    return {
        "status": "ok"
    }


# ---------------------------------------------------------
# UAV ingestion
# ---------------------------------------------------------

@app.post("/ingest/uav")
def ingest_uav(
    csv_path: str,
    flight_folder_path: str,
    db: Session = Depends(get_db)
):

    csv_path = safe_data_path(csv_path)
    flight_folder_path = safe_data_path(flight_folder_path)

    ingestor = UAVImageIngestor(
        sensor_id=5,
        flight_folder_path=flight_folder_path
    )

    observation_id = run_ingestion(
        ingestor,
        csv_path,
        db
    )

    return {
        "observation_id": observation_id,
        "status": "ingested"
    }

@app.post("/ingest/uav-exif")
def ingest_uav_exif(
    flight_folder_path: str,
    db: Session = Depends(get_db),
):
    flight_folder_path = safe_data_path(flight_folder_path)

    ingestor = ExifUAVIngestor(
        sensor_id=5,
        flight_folder_path=flight_folder_path,
    )

    observation_id = run_ingestion(ingestor, flight_folder_path, db)

    return {"observation_id": observation_id, "status": "ingested"}
# ---------------------------------------------------------
# Sentinel-2 ingestion
# ---------------------------------------------------------

@app.post("/ingest/sentinel2")
def ingest_sentinel2(
    safe_folder_path: str,
    db: Session = Depends(get_db)
):

    safe_folder_path = safe_data_path(safe_folder_path)

    ingestor = Sentinel2Ingestor(
        sensor_id=1,
        safe_folder_path=safe_folder_path
    )

    observation_id = run_ingestion(
        ingestor,
        safe_folder_path,
        db
    )

    return {
        "observation_id": observation_id,
        "status": "ingested"
    }


# ---------------------------------------------------------
# Sentinel-1 ingestion
# ---------------------------------------------------------

@app.post("/ingest/sentinel1")
def ingest_sentinel1(
    safe_folder_path: str,
    db: Session = Depends(get_db)
):

    safe_folder_path = safe_data_path(safe_folder_path)

    ingestor = Sentinel1Ingestor(
        sensor_id=2,
        safe_folder_path=safe_folder_path
    )

    observation_id = run_ingestion(
        ingestor,
        safe_folder_path,
        db
    )

    return {
        "observation_id": observation_id,
        "status": "ingested"
    }


# ---------------------------------------------------------
# NEXRAD ingestion
# ---------------------------------------------------------

@app.post("/ingest/nexrad")
def ingest_nexrad(
    file_path: str,
    db: Session = Depends(get_db)
):

    file_path = safe_data_path(file_path)

    ingestor = NEXRADIngestor(
        sensor_id=4,
        file_path=file_path
    )

    observation_id = run_ingestion(
        ingestor,
        file_path,
        db
    )

    return {
        "observation_id": observation_id,
        "status": "ingested"
    }


# ---------------------------------------------------------
# USGS 3DEP / LiDAR ingestion
# ---------------------------------------------------------

@app.post("/ingest/usgs3dep")
def ingest_usgs3dep(
    laz_file_path: str,
    acquired_at: datetime,
    db: Session = Depends(get_db)
):

    """
    Ingests an existing USGS 3DEP LAS/LAZ point-cloud file.

    The USGS3DEPIngestor:

        1. Reads the LiDAR header.
        2. Extracts CRS and bounding-box information.
        3. Creates the observation footprint.
        4. Calculates point density.
        5. Generates a hillshade preview.
        6. Stores the observation and LiDAR metadata.
    """

    laz_file_path = safe_data_path(laz_file_path)

    ingestor = USGS3DEPIngestor(
        sensor_id=3,
        laz_file_path=laz_file_path,
        acquired_at=acquired_at
    )

    observation_id = run_ingestion(
        ingestor,
        laz_file_path,
        db
    )

    return {
        "observation_id": observation_id,
        "status": "ingested"
    }


# ---------------------------------------------------------
# NOAA LiDAR test download + ingestion
# ---------------------------------------------------------

NOAA_LIDAR_URL = (
    "https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/"
    "laz/geoid18/8488/BLK_24/"
    "20141215_18SUJ120770.copc.laz"
)


@app.post("/fetch-and-ingest/noaa-lidar-test")
def fetch_and_ingest_noaa_lidar_test(
    db: Session = Depends(get_db)
):

    local_path = run_fetch(
        NOAA_LIDAR_URL,
        "/app/data/noaa_lidar"
    )

    acquired_at = datetime(
        2014,
        12,
        15,
        tzinfo=timezone.utc
    )

    ingestor = USGS3DEPIngestor(
        sensor_id=3,
        laz_file_path=local_path,
        acquired_at=acquired_at
    )

    observation_id = run_ingestion(
        ingestor,
        local_path,
        db
    )

    return {
        "observation_id": observation_id,
        "file_downloaded": local_path,
        "status": "ingested"
    }


# ---------------------------------------------------------
# NEXRAD test download + ingestion
# ---------------------------------------------------------

NEXRAD_TEST_URL = (
    "https://unidata-nexrad-level2.s3.amazonaws.com/"
    "2023/03/31/KTLX/"
    "KTLX20230331_000032_V06"
)


@app.post("/fetch-and-ingest/nexrad-test")
def fetch_and_ingest_nexrad_test(
    db: Session = Depends(get_db)
):

    local_path = run_fetch(
        NEXRAD_TEST_URL,
        "/app/data/nexrad"
    )

    ingestor = NEXRADIngestor(
        sensor_id=4,
        file_path=local_path
    )

    observation_id = run_ingestion(
        ingestor,
        local_path,
        db
    )

    return {
        "observation_id": observation_id,
        "file_downloaded": local_path,
        "status": "ingested"
    }
