
# pyright: reportMissingImports=false

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
import json
from typing import Optional
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from dotenv import load_dotenv

load_dotenv()

from sensor_client import get_observations_in_bbox, get_nearest_observations

from agent import analyze
from llm_client import phrase_answer, extract_place_name


app = FastAPI(title="GeoAI Agent")


# ---------------------------------------------------------------------------
# Global constants
# ---------------------------------------------------------------------------

WORLD_BBOX = {
    "min_lon": -180,
    "min_lat": -90,
    "max_lon": 180,
    "max_lat": 90
}

SEVERITY_ORDER = {
    "high": 0,
    "medium": 1,
    "low": 2,
    "info": 3
}


# ---------------------------------------------------------------------------
# CORS
#
# The Expo web dev server runs on a different port than this API, so the
# browser needs CORS allowed. Tighten allow_origins before deploying.
# ---------------------------------------------------------------------------

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Home
# ---------------------------------------------------------------------------

@app.get("/")
def home():
    return {
        "message": "GeoAI Agent is running"
    }


# ---------------------------------------------------------------------------
# Shared geographic analysis helpers
# ---------------------------------------------------------------------------

def _geocode_bbox(place: str, buffer: float = 0.3) -> Optional[dict]:
    """Nominatim lookup -> bbox around the place, or None."""

    query = urlencode({
        "q": place,
        "format": "json",
        "limit": 1
    })

    req = Request(
        f"https://nominatim.openstreetmap.org/search?{query}",
        headers={"User-Agent": "geoai-agent/1.0"},
    )

    try:
        with urlopen(req, timeout=10) as resp:
            results = json.load(resp)

    except Exception:
        return None

    if not results:
        return None

    lat = float(results[0]["lat"])
    lon = float(results[0]["lon"])

    return {
        "min_lon": lon - buffer,
        "min_lat": lat - buffer,
        "max_lon": lon + buffer,
        "max_lat": lat + buffer,
    }


def _run_analysis(bbox: dict, params: dict) -> dict:
    """Shared by /analyze and /ask."""

    try:
        observations = get_observations_in_bbox(**bbox)

    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to fetch observations: {exc}"
        )

    result = analyze(
        observations,
        bbox,
        **params
    )

    nearest = None

    if not observations:
        try:
            nearest = get_nearest_observations(
                (bbox["min_lat"] + bbox["max_lat"]) / 2,
                (bbox["min_lon"] + bbox["max_lon"]) / 2,
                limit=3,
            )

        except Exception:
            nearest = None  # bonus feature, never fail the analysis

    return {
        "status": "success",
        "bbox": bbox,
        "nearest": nearest,
        **result
    }


# ---------------------------------------------------------------------------
# Analyze a geographic area
# ---------------------------------------------------------------------------

@app.get("/analyze")
def analyze_area(
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    min_sensor_diversity: int = 2,
    min_observation_count: int = 3,
    stale_low_days: int = 30,
    stale_medium_days: int = 180,
    stale_high_days: int = 365,
):
    bbox = {
        "min_lon": min_lon,
        "min_lat": min_lat,
        "max_lon": max_lon,
        "max_lat": max_lat,
    }

    return _run_analysis(
        bbox,
        {
            "min_sensor_diversity": min_sensor_diversity,
            "min_observation_count": min_observation_count,
            "stale_low_days": stale_low_days,
            "stale_medium_days": stale_medium_days,
            "stale_high_days": stale_high_days,
        },
    )


# ---------------------------------------------------------------------------
# Natural-language question answering
# ---------------------------------------------------------------------------

@app.get("/ask")
def ask(
    question: str,
    min_lon: Optional[float] = None,
    min_lat: Optional[float] = None,
    max_lon: Optional[float] = None,
    max_lat: Optional[float] = None,
    min_sensor_diversity: int = 2,
    min_observation_count: int = 3,
    stale_low_days: int = 30,
    stale_medium_days: int = 180,
    stale_high_days: int = 365,
):
    """Natural-language front end over /analyze.

    Uses the supplied bbox, otherwise the place named in the question.
    The LLM only extracts the place and phrases the computed result.
    """

    place = None

    if None not in (min_lon, min_lat, max_lon, max_lat):
        bbox = {
            "min_lon": min_lon,
            "min_lat": min_lat,
            "max_lon": max_lon,
            "max_lat": max_lat,
        }

    else:
        place = extract_place_name(question)

        if not place:
            raise HTTPException(
                status_code=422,
                detail=(
                    "No place found in your question. Name a place "
                    "(e.g. 'near Oklahoma City') or click the map."
                ),
            )

        bbox = _geocode_bbox(place)

        if bbox is None:
            raise HTTPException(
                status_code=422,
                detail=f"Couldn't locate '{place}'."
            )

    data = _run_analysis(
        bbox,
        {
            "min_sensor_diversity": min_sensor_diversity,
            "min_observation_count": min_observation_count,
            "stale_low_days": stale_low_days,
            "stale_medium_days": stale_medium_days,
            "stale_high_days": stale_high_days,
        },
    )

    return {
        **data,
        "question": question,
        "place": place,
        "nl_answer": phrase_answer(question, data),
    }


# ---------------------------------------------------------------------------
# Global alerts
#
# Runs the same GeoAI rule engine across the entire dataset instead of a
# user-selected bbox.
#
# Only meaningful global-scale alerts are returned:
#   - coverage gaps
#   - maintenance / stale-data alerts
#
# Fusion opportunities and deployment suggestions are intentionally excluded.
# Those rules depend on spatial/time relationships inside a meaningful bbox.
# Running them worldwide could produce meaningless matches between unrelated
# sensors on different continents.
# ---------------------------------------------------------------------------

@app.get("/global-alerts")
def global_alerts(limit: int = 5):
    """
    Runs the same rule engine across the entire dataset (not a user-clicked
    bbox), and returns only the alerts that remain meaningful at global scale.

    Included:
        - coverage_gap
        - maintenance

    Excluded:
        - fusion opportunities
        - deployment suggestions
    """

    try:
        observations = get_observations_in_bbox(**WORLD_BBOX)

    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to fetch observations: {exc}"
        )

    result = analyze(
        observations,
        WORLD_BBOX
    )

    alerts = [
        recommendation
        for recommendation in result["recommendations"]
        if recommendation["category"] in (
            "coverage_gap",
            "maintenance"
        )
    ]

    alerts.sort(
        key=lambda recommendation: SEVERITY_ORDER.get(
            recommendation["severity"],
            99
        )
    )

    return {
        "status": "success",
        "total_observations": len(observations),
        "alerts": alerts[:limit],
    }
