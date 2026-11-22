
from datetime import datetime, timezone
from typing import Any, Optional


# =========================================================
# CONFIGURATION
# =========================================================

# Below this many distinct sensor types in a bbox,
# flag it as a coverage gap.

MIN_SENSOR_DIVERSITY = 2


# Below this many total observations in a bbox,
# flag it as sparse.

MIN_OBSERVATION_COUNT = 3


# Staleness severity tiers, in days since the most
# recent observation.

# Below STALE_LOW_DAYS: not flagged.
STALE_LOW_DAYS = 30

# 180-365 days -> medium
STALE_MEDIUM_DAYS = 180

# 365+ days -> high
STALE_HIGH_DAYS = 365


# Observations from different sensors within this
# window count as co-located in time.

FUSION_TIME_WINDOW_DAYS = 14


# Deployment recommendation grid size.
# The bbox is divided into a 4x4 grid.

DEPLOYMENT_GRID_SIZE = 4


# =========================================================
# STALENESS HELPERS
# =========================================================

def _staleness_severity(
    age_days: int,
    medium_days: int,
    high_days: int,
) -> str:

    if age_days >= high_days:
        return "high"

    if age_days >= medium_days:
        return "medium"

    return "low"


# =========================================================
# SENSOR HELPERS
# =========================================================

def _sensor_name(obs: dict) -> str:
    """
    Get the sensor name supplied by the backend.

    No hardcoded sensor ID mapping is maintained here.
    """

    return obs.get("sensor_name") or str(
        obs.get("sensor_id")
    )


# =========================================================
# GEOGRAPHIC HELPERS
# =========================================================

def _bbox_center(bbox: dict) -> dict:

    return {
        "lat": (
            bbox["min_lat"] + bbox["max_lat"]
        ) / 2,

        "lon": (
            bbox["min_lon"] + bbox["max_lon"]
        ) / 2,
    }


def _centroid_of(
    observations: list,
) -> Optional[dict]:

    lats = [
        o["centroid"]["lat"]
        for o in observations
        if o.get("centroid")
    ]

    lons = [
        o["centroid"]["lon"]
        for o in observations
        if o.get("centroid")
    ]

    if not lats:
        return None

    return {
        "lat": sum(lats) / len(lats),
        "lon": sum(lons) / len(lons),
    }


# =========================================================
# DEPLOYMENT LOCATION RECOMMENDATIONS
# =========================================================

def suggest_deployment_locations(
    observations: list,
    bbox: dict,
    grid_size: int = DEPLOYMENT_GRID_SIZE,
    top_n: int = 2,
) -> list:
    """
    Divides the bbox into a grid_size x grid_size grid.

    Counts observations whose centroids fall inside
    each grid cell.

    Returns the top_n emptiest cells as suggested
    deployment locations.

    Important:
        The backend filters observations using footprint
        intersection.

        Therefore, an observation's centroid may fall
        outside the requested bbox even when its footprint
        intersects the bbox.

        Such observations must not be counted as covered
        when generating deployment suggestions.

    This is a simple, explainable spatial-coverage
    heuristic, not a trained model.
    """

    if grid_size <= 0 or top_n <= 0:
        return []

    lon_step = (
        bbox["max_lon"] - bbox["min_lon"]
    ) / grid_size

    lat_step = (
        bbox["max_lat"] - bbox["min_lat"]
    ) / grid_size

    if lon_step <= 0 or lat_step <= 0:
        return []

    # -----------------------------------------------------
    # INITIALIZE EVERY GRID CELL
    # -----------------------------------------------------

    grid_counts = {}

    for row in range(grid_size):

        for col in range(grid_size):

            grid_counts[(row, col)] = 0

    # -----------------------------------------------------
    # COUNT OBSERVATIONS INSIDE EACH GRID CELL
    # -----------------------------------------------------

    for obs in observations:

        centroid = obs.get("centroid")

        if not centroid:
            continue

        # -------------------------------------------------
        # B10 FIX:
        # Only count observations whose centroid is
        # actually inside the requested bounding box.
        #
        # The backend uses footprint intersection, so
        # a footprint can intersect the bbox while its
        # centroid remains outside it.
        #
        # Do not clamp those observations into grid cells.
        # -------------------------------------------------

        if not (
            bbox["min_lon"]
            <= centroid["lon"]
            <= bbox["max_lon"]

            and

            bbox["min_lat"]
            <= centroid["lat"]
            <= bbox["max_lat"]
        ):
            continue

        # -------------------------------------------------
        # DETERMINE GRID CELL
        # -------------------------------------------------

        col = int(
            (
                centroid["lon"] - bbox["min_lon"]
            ) / lon_step
        )

        row = int(
            (
                centroid["lat"] - bbox["min_lat"]
            ) / lat_step
        )

        # -------------------------------------------------
        # CLAMP BOUNDARY OBSERVATIONS
        #
        # This is safe now because centroids outside
        # the bbox have already been excluded.
        # -------------------------------------------------

        col = min(
            max(col, 0),
            grid_size - 1,
        )

        row = min(
            max(row, 0),
            grid_size - 1,
        )

        grid_counts[(row, col)] += 1

    # -----------------------------------------------------
    # SORT CELLS BY OBSERVATION COUNT
    # -----------------------------------------------------

    sorted_cells = sorted(
        grid_counts.items(),
        key=lambda item: item[1],
    )

    # -----------------------------------------------------
    # GENERATE DEPLOYMENT SUGGESTIONS
    # -----------------------------------------------------

    suggestions = []

    for (row, col), count in sorted_cells[:top_n]:

        cell_center_lat = (
            bbox["min_lat"]
            + (row + 0.5) * lat_step
        )

        cell_center_lon = (
            bbox["min_lon"]
            + (col + 0.5) * lon_step
        )

        suggestions.append({
            "lat": cell_center_lat,

            "lon": cell_center_lon,

            "observation_count": count,

            "reason": (
                f"This grid cell has {count} observation(s), "
                f"the lowest in the queried area — a deployment "
                f"here would improve coverage uniformity."
            ),
        })

    return suggestions


# =========================================================
# TIMESTAMP PARSING
# =========================================================

def _parse_time(value: Any):

    if not value or not isinstance(value, str):
        return None

    try:

        # Handle both:
        # 2025-01-01T12:00:00Z
        # 2025-01-01T12:00:00+00:00

        return datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

    except ValueError:

        return None


# =========================================================
# MAIN GEOAI ANALYSIS
# =========================================================

def analyze(
    observations: list,
    bbox: dict,
    min_sensor_diversity: int = MIN_SENSOR_DIVERSITY,
    min_observation_count: int = MIN_OBSERVATION_COUNT,
    stale_low_days: int = STALE_LOW_DAYS,
    stale_medium_days: int = STALE_MEDIUM_DAYS,
    stale_high_days: int = STALE_HIGH_DAYS,
) -> dict:
    """
    Main GeoAI analysis entry point.

    Takes observation records for a bbox.

    Each observation should carry:
        - sensor_id
        - sensor_name
        - sensor_type
        - acquired_at
        - observation_id
        - centroid

    Returns:
        - summary
        - recommendations
        - deployment_suggestions
        - degraded

    Uses simple, explainable rules rather than a trained
    machine-learning model.

    Threshold values can be overridden by callers.
    """

    # -----------------------------------------------------
    # NO OBSERVATIONS
    # -----------------------------------------------------

    if not observations:

        return {
            "summary": (
                "No sensor observations found in the requested area."
            ),

            "recommendations": [],

            "deployment_suggestions": [],

            "degraded": False,
        }

    center = _bbox_center(bbox)

    count = len(observations)

    # -----------------------------------------------------
    # IDENTIFY DISTINCT SENSOR TYPES
    # -----------------------------------------------------

    sensors_present = sorted({
        _sensor_name(obs)
        for obs in observations
    })

    recommendations = []

    # =====================================================
    # RULE 1: SPARSE COVERAGE
    # =====================================================

    if count < min_observation_count:

        recommendations.append({

            "id": "sparse-coverage",

            "title": "Sparse sensor coverage",

            "description": (
                f"Only {count} observation(s) found in this area. "
                f"Consider scheduling additional passes or deployments "
                f"to improve coverage."
            ),

            "severity": "medium",

            "category": "coverage_gap",

            # Reasoning trace

            "rule": "min_observation_count",

            "threshold": min_observation_count,

            "measured": count,

            **center,
        })

    # =====================================================
    # RULE 2: LOW SENSOR DIVERSITY
    # =====================================================

    if len(sensors_present) < min_sensor_diversity:

        recommendations.append({

            "id": "low-sensor-diversity",

            "title": "Limited sensor diversity",

            "description": (
                f"Data here comes from only "
                f"{len(sensors_present)} sensor type"
                f"{'s' if len(sensors_present) != 1 else ''} "
                f"({', '.join(sensors_present) if sensors_present else 'none'}). "
                f"Fusing additional sensor types would give a fuller picture."
            ),

            "severity": "low",

            "category": "coverage_gap",

            # Reasoning trace

            "rule": "min_sensor_diversity",

            "threshold": min_sensor_diversity,

            "measured": len(sensors_present),

            **center,
        })

    # =====================================================
    # RULE 3: STALE DATA, GROUPED BY SENSOR
    # =====================================================

    now = datetime.now(timezone.utc)

    by_sensor: dict = {}

    for obs in observations:

        by_sensor.setdefault(
            _sensor_name(obs),
            [],
        ).append(obs)

    for sensor_name, sensor_obs in by_sensor.items():

        times = [
            _parse_time(obs.get("acquired_at"))
            for obs in sensor_obs
        ]

        times = [
            timestamp
            for timestamp in times
            if timestamp is not None
        ]

        if not times:
            continue

        most_recent = max(times)

        age_days = (
            now - most_recent
        ).days

        if age_days >= stale_low_days:

            loc = (
                _centroid_of(sensor_obs)
                or center
            )

            severity = _staleness_severity(
                age_days,
                stale_medium_days,
                stale_high_days,
            )

            urgency = (
                "no refresh has occurred in a long time — "
                "this likely needs attention"
                if severity == "high"

                else
                "a refresh pass may be worthwhile"
            )

            # Find the actual observation that produced
            # the most recent timestamp.

            newest_obs = max(
                sensor_obs,
                key=lambda obs: (
                    _parse_time(
                        obs.get("acquired_at")
                    ) or now
                ),
            )

            recommendations.append({

                "id": (
                    f"stale-"
                    f"{sensor_name.lower().replace(' ', '-')}"
                ),

                "title": f"Stale {sensor_name} data",

                "description": (
                    f"Most recent {sensor_name} observation in this "
                    f"area is {age_days} days old — {urgency}."
                ),

                "severity": severity,

                "category": "maintenance",

                # Reasoning trace

                "rule": "stale_low_days",

                "threshold": stale_low_days,

                "measured": age_days,

                # Exact observation responsible
                # for the warning.

                "observation_id": newest_obs.get(
                    "observation_id"
                ),

                **loc,
            })

    # =====================================================
    # RULE 4: FUSION OPPORTUNITY
    # Closest cross-sensor time match
    # =====================================================

    if len(sensors_present) >= 2:

        # Group all timed observations by sensor.
        #
        # We intentionally do not keep only the latest
        # observation. We want the closest pair of
        # observations in time between different sensors.

        obs_by_sensor: dict = {}

        for obs in observations:

            timestamp = _parse_time(
                obs.get("acquired_at")
            )

            if timestamp is None:
                continue

            obs_by_sensor.setdefault(
                _sensor_name(obs),
                [],
            ).append({

                "time": timestamp,

                "obs": obs,

            })

        sensor_names_list = list(
            obs_by_sensor.keys()
        )

        # -------------------------------------------------
        # CHECK EVERY UNIQUE PAIR OF SENSOR TYPES
        # -------------------------------------------------

        for i in range(
            len(sensor_names_list)
        ):

            for j in range(
                i + 1,
                len(sensor_names_list),
            ):

                name_a = sensor_names_list[i]

                name_b = sensor_names_list[j]

                # Find closest-in-time observation pair.

                best_pair = None

                best_gap = None

                for entry_a in obs_by_sensor[name_a]:

                    for entry_b in obs_by_sensor[name_b]:

                        gap_days = abs(
                            (
                                entry_a["time"]
                                - entry_b["time"]
                            ).days
                        )

                        if (
                            best_gap is None
                            or gap_days < best_gap
                        ):

                            best_gap = gap_days

                            best_pair = (
                                entry_a,
                                entry_b,
                            )

                # -------------------------------------------------
                # ONLY RECOMMEND FUSION IF WITHIN TIME WINDOW
                # -------------------------------------------------

                if (
                    best_pair is not None
                    and best_gap is not None
                    and best_gap <= FUSION_TIME_WINDOW_DAYS
                ):

                    entry_a, entry_b = best_pair

                    loc = (
                        _centroid_of([
                            entry_a["obs"],
                            entry_b["obs"],
                        ])
                        or center
                    )

                    recommendations.append({

                        "id": (
                            f"fusion-opportunity-"
                            f"{name_a.lower()}-"
                            f"{name_b.lower()}"
                        ).replace(" ", "-"),

                        "title": (
                            f"Fusion opportunity: "
                            f"{name_a} + {name_b}"
                        ),

                        "description": (
                            f"{name_a} and {name_b} have observations "
                            f"in this area within {best_gap} day(s) "
                            f"of each other — a strong candidate "
                            f"for multi-sensor fusion analysis."
                        ),

                        "severity": "info",

                        "category": "fusion_opportunity",

                        # Reasoning trace

                        "rule": "fusion_time_window_days",

                        "threshold": FUSION_TIME_WINDOW_DAYS,

                        "measured": best_gap,

                        **loc,
                    })

    # =====================================================
    # DEPLOYMENT SUGGESTIONS
    # =====================================================

    deployment_suggestions = []

    # Only generate deployment recommendations when
    # there are enough observations to make the grid
    # meaningful.

    if count >= min_observation_count:

        deployment_suggestions = suggest_deployment_locations(
            observations,
            bbox,
        )

    # =====================================================
    # SUMMARY
    # =====================================================

    summary = (
        f"Found {count} observation(s) from "
        f"{len(sensors_present)} sensor type"
        f"{'s' if len(sensors_present) != 1 else ''} "
        f"({', '.join(sensors_present)}) in this area."
    )

    # =====================================================
    # FINAL RESPONSE
    # =====================================================

    return {

        "summary": summary,

        "recommendations": recommendations,

        "deployment_suggestions": deployment_suggestions,

        "degraded": False,
    }
