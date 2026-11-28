
"""Exploratory validation of Sentinel-1 SAR ship candidates against NOAA AIS.

Run inside the backend container:

    python scripts/validate_ships_ais.py OBSERVATION_ID AIS_CSV \
        --zone MIN_LON MIN_LAT MAX_LON MAX_LAT \
        [--pol VV] [--sea-db DB] [--k 7] [--min-z 8.5]

Important:
- AIS association is corroborative evidence, not definitive ground truth.
- Matching distances and gates are provisional heuristics.
- The reported association rates must not be interpreted as
  independently measured precision or recall.
"""

import argparse
import csv
import glob
import io
import os
import re
import sys
import zipfile

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from statistics import median

import numpy as np
import rasterio

from scipy.interpolate import LinearNDInterpolator
from scipy.optimize import linear_sum_assignment

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import detect_ships_sar as sar

from app.database import SessionLocal
from app.models.observation import Observation


# Sentinel-1 GRDH nominal pixel spacing.
# This is an approximation for the current row/column distance calculation.
PIX_M = 10.0

# Provisional spatial association gates.
# These are NOT calibrated geolocation-error measurements.
RANGE_TOL_M = 250.0
AZ_BASE_M = 250.0
AZ_PER_MS = 130.0

KNOT_TO_MS = 0.514444

# AIS reports considered around the acquisition midpoint.
WINDOW = timedelta(minutes=10)

# Maximum allowed time from the midpoint to either bracketing AIS fix.
MAX_GAP_S = 300

BIG = 1e12

LENGTH_BINS = [
    (0, 20, "< 20 m"),
    (20, 50, "20-50 m"),
    (50, 100, "50-100 m"),
    (100, 1e9, ">= 100 m"),
]


def parse_utc(value):
    """Parse a timestamp and return a timezone-aware UTC datetime."""
    value = str(value).strip()

    if not value:
        raise ValueError("Empty timestamp")

    value = value.replace("Z", "+00:00")
    result = datetime.fromisoformat(value)

    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    else:
        result = result.astimezone(timezone.utc)

    return result


def scene_mid_time(scene_path):
    manifest_path = os.path.join(scene_path, "manifest.safe")

    if not os.path.isfile(manifest_path):
        raise FileNotFoundError(
            f"Sentinel-1 manifest not found: {manifest_path}"
        )

    with open(manifest_path, encoding="utf-8") as f:
        text = f.read()

    start = re.search(
        r"<safe:startTime>([^<]+)</safe:startTime>",
        text
    )

    stop = re.search(
        r"<safe:stopTime>([^<]+)</safe:stopTime>",
        text
    )

    if not start or not stop:
        raise ValueError(
            "Could not find acquisition startTime/stopTime "
            "in manifest.safe"
        )

    t0 = parse_utc(start.group(1))
    t1 = parse_utc(stop.group(1))

    if t1 < t0:
        raise ValueError("Scene stop time is earlier than start time")

    return t0 + (t1 - t0) / 2


@contextmanager
def open_ais(path):
    """Open a CSV or a ZIP containing a CSV, closing all resources safely."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"AIS file not found: {path}")

    if path.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as archive:
            csv_names = sorted(
                name for name in archive.namelist()
                if name.lower().endswith(".csv")
            )

            if not csv_names:
                raise ValueError("The AIS ZIP archive contains no CSV file")

            with archive.open(csv_names[0]) as raw:
                with io.TextIOWrapper(
                    raw,
                    encoding="utf-8-sig",
                    newline=""
                ) as f:
                    yield f
    else:
        with open(
            path,
            newline="",
            encoding="utf-8-sig"
        ) as f:
            yield f


def read_ais(path, t_mid, zone):
    """Read AIS records, normalize column names, and group by MMSI."""
    lo = t_mid - WINDOW
    hi = t_mid + WINDOW

    min_lon, min_lat, max_lon, max_lat = zone

    # Small geographic margin allows tracks entering the scene area
    # during the selected time window to be considered.
    margin = 0.1

    tracks = {}

    required = {
        "mmsi",
        "base_date_time",
        "latitude",
        "longitude",
        "sog",
        "length",
    }

    with open_ais(path) as f:
        reader = csv.DictReader(f)

        if not reader.fieldnames:
            raise ValueError("AIS CSV has no header")

        reader.fieldnames = [
            str(name).strip().lower()
            for name in reader.fieldnames
        ]

        missing = required - set(reader.fieldnames)

        if missing:
            raise ValueError(
                f"AIS CSV is missing columns: {sorted(missing)}. "
                f"Found: {reader.fieldnames}"
            )

        for row in reader:
            try:
                lat = float(row["latitude"])
                lon = float(row["longitude"])
                timestamp = parse_utc(row["base_date_time"])
            except (KeyError, TypeError, ValueError):
                continue

            if not np.isfinite(lat) or not np.isfinite(lon):
                continue

            if not (
                min_lat - margin <= lat <= max_lat + margin
                and min_lon - margin <= lon <= max_lon + margin
            ):
                continue

            if not lo <= timestamp <= hi:
                continue

            try:
                sog = float(row.get("sog", ""))
                if not np.isfinite(sog) or sog < 0 or sog >= 102:
                    sog = float("nan")
            except (TypeError, ValueError):
                sog = float("nan")

            try:
                length = float(row.get("length", ""))
                if not np.isfinite(length) or length <= 0:
                    length = float("nan")
            except (TypeError, ValueError):
                length = float("nan")

            mmsi = str(row.get("mmsi", "")).strip()

            if not mmsi:
                continue

            tracks.setdefault(mmsi, []).append(
                (timestamp, lat, lon, sog, length)
            )

    return tracks


def vessel_at(track, t_mid):
    """Estimate a vessel's position at the scene midpoint."""
    track = sorted(track, key=lambda point: point[0])

    before = [
        point for point in track
        if point[0] <= t_mid
    ]

    after = [
        point for point in track
        if point[0] >= t_mid
    ]

    if not before or not after:
        return None

    p = before[-1]
    q = after[0]

    before_gap = (t_mid - p[0]).total_seconds()
    after_gap = (q[0] - t_mid).total_seconds()

    if before_gap > MAX_GAP_S or after_gap > MAX_GAP_S:
        return None

    span = (q[0] - p[0]).total_seconds()

    fraction = (
        0.0 if span == 0
        else before_gap / span
    )

    # Linear interpolation in latitude/longitude.
    # Appropriate as a local approximation over this short interval,
    # not a full geodesic track interpolation.
    lat = p[1] + fraction * (q[1] - p[1])
    lon = p[2] + fraction * (q[2] - p[2])

    speeds = [
        point[3] for point in (p, q)
        if np.isfinite(point[3])
    ]

    sog = (
        float(np.mean(speeds))
        if speeds else float("nan")
    )

    lengths = [
        point[4] for point in track
        if np.isfinite(point[4]) and point[4] > 0
    ]

    # Median is less sensitive than maximum to an isolated bad
    # length value in the AIS track.
    length = (
        float(median(lengths))
        if lengths else float("nan")
    )

    return lat, lon, sog, length


def lonlat_to_pixel(grid):
    """Build geographic-coordinate to SAR pixel interpolators."""
    rows, cols, lon, lat = grid

    rr, cc = np.meshgrid(rows, cols, indexing="ij")

    lon_flat = np.asarray(lon).ravel()
    lat_flat = np.asarray(lat).ravel()
    row_flat = rr.ravel().astype(float)
    col_flat = cc.ravel().astype(float)

    valid = (
        np.isfinite(lon_flat)
        & np.isfinite(lat_flat)
        & np.isfinite(row_flat)
        & np.isfinite(col_flat)
    )

    points = np.column_stack(
        (lon_flat[valid], lat_flat[valid])
    )

    if len(points) < 3:
        raise ValueError(
            "Not enough valid GCP points to interpolate AIS positions"
        )

    if len(np.unique(points, axis=0)) < 3:
        raise ValueError(
            "Not enough unique GCP coordinates for interpolation"
        )

    row_interpolator = LinearNDInterpolator(
        points,
        row_flat[valid]
    )

    col_interpolator = LinearNDInterpolator(
        points,
        col_flat[valid]
    )

    def convert(lon_value, lat_value):
        row = np.asarray(
            row_interpolator(lon_value, lat_value)
        ).item()

        col = np.asarray(
            col_interpolator(lon_value, lat_value)
        ).item()

        return row, col

    return convert


def main():
    parser = argparse.ArgumentParser(
        description="Exploratory Sentinel-1 SAR and AIS association"
    )

    parser.add_argument("observation_id", type=int)
    parser.add_argument("ais_file")

    parser.add_argument(
        "--zone",
        type=float,
        nargs=4,
        required=True,
        metavar=("MIN_LON", "MIN_LAT", "MAX_LON", "MAX_LAT")
    )

    parser.add_argument("--pol", default="VV")
    parser.add_argument("--sea-db", type=float, default=None)
    parser.add_argument("--k", type=float, default=7.0)
    parser.add_argument("--min-z", type=float, default=8.5)
    parser.add_argument("--land-file", default=None)
    parser.add_argument("--land-buffer-m", type=float, default=1000.0)

    args = parser.parse_args()

    if args.pol.upper() not in ("VV", "VH"):
        parser.error("--pol must be VV or VH")

    min_lon, min_lat, max_lon, max_lat = args.zone

    if min_lon >= max_lon or min_lat >= max_lat:
        parser.error("--zone must have minimum coordinates below maximum coordinates")

    zone = (min_lon, min_lat, max_lon, max_lat)

    # ---------------------------------------------------------
    # 1. Load Sentinel-1 observation
    # ---------------------------------------------------------

    db = SessionLocal()

    try:
        obs = (
            db.query(Observation)
            .filter(
                Observation.observation_id == args.observation_id,
                Observation.sensor_id == 2
            )
            .first()
        )

        if obs is None:
            parser.error(
                f"Observation {args.observation_id} "
                "is not a registered Sentinel-1 observation"
            )

        scene_path = obs.file_path
        obs_id = obs.observation_id

    finally:
        db.close()

    t_mid = scene_mid_time(scene_path)

    print("Scene midpoint (UTC):", t_mid.isoformat())
    print("AIS input:", args.ais_file)
    print("Polarization:", args.pol.upper())
    print("Detector settings: k =", args.k, "| min-z =", args.min_z)

    # ---------------------------------------------------------
    # 2. Load SAR scene and generate detections
    # ---------------------------------------------------------

    files = glob.glob(
        os.path.join(
            scene_path,
            "measurement",
            f"*-{args.pol.lower()}-*.tiff"
        )
    )

    if not files:
        raise FileNotFoundError(
            f"No {args.pol.upper()} measurement TIFF found in {scene_path}"
        )

    with rasterio.open(files[0]) as src:
        height = src.height
        width = src.width

        grid = sar.load_gcp_grid(src)

        sea, mask_text = sar.build_sea_mask(
            src,
            grid,
            args.land_file,
            args.land_buffer_m,
            args.sea_db
        )

        print(mask_text)

        print(
            f"Sea cells: {sea.mean():.0%}"
        )

        detections = [
            detection
            for detection in sar.find_ships(src, sea, args.k)
            if detection["z"] >= args.min_z
        ]

    if detections:
        lon_values, lat_values = sar.pixel_to_lonlat(
            grid,
            np.array([d["row"] for d in detections]),
            np.array([d["col"] for d in detections])
        )

        for detection, lon, lat in zip(
            detections,
            lon_values,
            lat_values
        ):
            detection["lon"] = float(lon)
            detection["lat"] = float(lat)

    detections = [
        d for d in detections
        if np.isfinite(d["lon"])
        and np.isfinite(d["lat"])
        and min_lon <= d["lon"] <= max_lon
        and min_lat <= d["lat"] <= max_lat
    ]

    print("SAR detections inside zone:", len(detections))

    # ---------------------------------------------------------
    # 3. Read and group AIS records
    # ---------------------------------------------------------

    print("Reading AIS records...")

    tracks = read_ais(
        args.ais_file,
        t_mid,
        zone
    )

    print("Unique MMSI tracks in AIS time/area filter:", len(tracks))

    to_pixel = lonlat_to_pixel(grid)

    vessels = []

    skipped = {
        "no valid bracketing fixes": 0,
        "outside requested zone": 0,
        "outside image": 0,
    }

    for mmsi, track in tracks.items():
        position = vessel_at(track, t_mid)

        if position is None:
            skipped["no valid bracketing fixes"] += 1
            continue

        lat, lon, sog, length = position

        if not (
            min_lon <= lon <= max_lon
            and min_lat <= lat <= max_lat
        ):
            skipped["outside requested zone"] += 1
            continue

        row, col = to_pixel(lon, lat)

        if (
            not np.isfinite(row)
            or not np.isfinite(col)
            or not (0 <= row < height)
            or not (0 <= col < width)
        ):
            skipped["outside image"] += 1
            continue

        sea_row = min(
            int(row) // sar.F,
            sea.shape[0] - 1
        )

        sea_col = min(
            int(col) // sar.F,
            sea.shape[1] - 1
        )

        searchable = bool(sea[sea_row, sea_col])

        vessels.append({
            "mmsi": mmsi,
            "lat": lat,
            "lon": lon,
            "sog": sog,
            "length": length,
            "row": row,
            "col": col,
            "searchable": searchable,
        })

    searchable_indices = [
        i for i, vessel in enumerate(vessels)
        if vessel["searchable"]
    ]

    print("\nAIS vessel positions at scene midpoint:", len(vessels))
    print("Skipped:", skipped)

    print(
        "Inside searched sea mask:",
        len(searchable_indices)
    )

    print(
        "Excluded by sea mask:",
        len(vessels) - len(searchable_indices)
    )

    # ---------------------------------------------------------
    # 4. One-to-one AIS/SAR association
    # ---------------------------------------------------------

    print("\nMatching configuration:")
    print("  Range tolerance:", RANGE_TOL_M, "m")
    print("  Stationary azimuth tolerance:", AZ_BASE_M, "m")
    print("  Speed-dependent azimuth adjustment:", AZ_PER_MS, "m per m/s")
    print("  Nominal pixel spacing used:", PIX_M, "m")
    print("  WARNING: These are provisional heuristic settings.")

    # Only vessels inside the searched sea mask participate.
    # This prevents excluded AIS vessels from taking detections
    # away from eligible vessels during assignment.

    cost = np.full(
        (len(searchable_indices), len(detections)),
        BIG,
        dtype=float
    )

    offsets = {}

    for matrix_row, vessel_index in enumerate(searchable_indices):
        vessel = vessels[vessel_index]

        speed_ms = (
            0.0
            if not np.isfinite(vessel["sog"])
            else vessel["sog"] * KNOT_TO_MS
        )

        azimuth_gate = AZ_BASE_M + AZ_PER_MS * speed_ms

        for detection_index, detection in enumerate(detections):
            row_offset = (
                detection["row"] - vessel["row"]
            ) * PIX_M

            col_offset = (
                detection["col"] - vessel["col"]
            ) * PIX_M

            if (
                abs(col_offset) <= RANGE_TOL_M
                and abs(row_offset) <= azimuth_gate
            ):
                distance = float(
                    np.hypot(row_offset, col_offset)
                )

                cost[matrix_row, detection_index] = distance

                offsets[(matrix_row, detection_index)] = (
                    row_offset,
                    col_offset
                )

    pairs = []

    if cost.shape[0] > 0 and cost.shape[1] > 0:
        assigned_rows, assigned_cols = linear_sum_assignment(cost)

        for matrix_row, detection_index in zip(
            assigned_rows,
            assigned_cols
        ):
            if cost[matrix_row, detection_index] >= BIG:
                continue

            vessel_index = searchable_indices[matrix_row]

            pairs.append((
                vessel_index,
                int(detection_index),
                float(cost[matrix_row, detection_index]),
                offsets[(matrix_row, detection_index)]
            ))

    vessel_hits = {
        vessel_index for vessel_index, _, _, _ in pairs
    }

    detection_hits = {
        detection_index for _, detection_index, _, _ in pairs
    }

    # ---------------------------------------------------------
    # 5. Report AIS-based association statistics
    # ---------------------------------------------------------

    print("\nAIS-BASED VESSEL ASSOCIATION")
    print(
        "Matched searchable AIS vessels:",
        f"{len(vessel_hits)}/{len(searchable_indices)}"
    )

    for lower, upper, label in LENGTH_BINS:
        indices = [
            i for i in searchable_indices
            if np.isfinite(vessels[i]["length"])
            and lower <= vessels[i]["length"] < upper
        ]

        hits = sum(
            i in vessel_hits
            for i in indices
        )

        percentage = (
            f" ({hits / len(indices):.1%})"
            if indices else ""
        )

        print(
            f"  {label:>10}: "
            f"{hits}/{len(indices)}{percentage}"
        )

    unknown_length = [
        i for i in searchable_indices
        if not np.isfinite(vessels[i]["length"])
    ]

    unknown_hits = sum(
        i in vessel_hits
        for i in unknown_length
    )

    print(
        "  Unknown length:",
        f"{unknown_hits}/{len(unknown_length)}"
    )

    print("\nSAR DETECTION ASSOCIATION")

    print(
        "Matched to searchable AIS vessels:",
        f"{len(detection_hits)}/{len(detections)}"
    )

    print(
        "Unconfirmed SAR detections:",
        len(detections) - len(detection_hits)
    )

    print(
        "Unconfirmed does NOT mean false positive. "
        "These detections require independent review."
    )

    # ---------------------------------------------------------
    # 6. Offset statistics
    # ---------------------------------------------------------

    stationary = [
        distance
        for vessel_index, _, distance, _ in pairs
        if np.isfinite(vessels[vessel_index]["sog"])
        and vessels[vessel_index]["sog"] < 0.5
    ]

    moving = [
        distance
        for vessel_index, _, distance, _ in pairs
        if np.isfinite(vessels[vessel_index]["sog"])
        and vessels[vessel_index]["sog"] >= 0.5
    ]

    if stationary:
        print("\nStationary-vessel association offsets:")
        print("  Count:", len(stationary))
        print("  Median:", f"{np.median(stationary):.1f} m")
        print("  90th percentile:", f"{np.percentile(stationary, 90):.1f} m")

    if moving:
        print("\nMoving-vessel association offsets:")
        print("  Count:", len(moving))
        print("  Median:", f"{np.median(moving):.1f} m")
        print("  90th percentile:", f"{np.percentile(moving, 90):.1f} m")

    # ---------------------------------------------------------
    # 7. Export all three association reports
    # ---------------------------------------------------------

    matched_path = (
        f"/app/data/ais_validation_{obs_id}_matched.csv"
    )

    with open(matched_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)

        writer.writerow([
            "mmsi",
            "ais_lat",
            "ais_lon",
            "sog_kn",
            "length_m",
            "sar_lat",
            "sar_lon",
            "sar_z",
            "sar_area_px",
            "row_offset_m_approx",
            "col_offset_m_approx",
            "distance_m_approx",
        ])

        for vessel_index, detection_index, distance, offset in pairs:
            vessel = vessels[vessel_index]
            detection = detections[detection_index]

            row_offset, col_offset = offset

            writer.writerow([
                vessel["mmsi"],
                f"{vessel['lat']:.7f}",
                f"{vessel['lon']:.7f}",
                vessel["sog"],
                vessel["length"],
                f"{detection['lat']:.7f}",
                f"{detection['lon']:.7f}",
                f"{detection['z']:.3f}",
                detection["area"],
                f"{row_offset:.1f}",
                f"{col_offset:.1f}",
                f"{distance:.1f}",
            ])

    unconfirmed_path = (
        f"/app/data/ais_validation_{obs_id}_unconfirmed.csv"
    )

    with open(
        unconfirmed_path,
        "w",
        newline="",
        encoding="utf-8"
    ) as f:
        writer = csv.writer(f)

        writer.writerow([
            "lat",
            "lon",
            "z",
            "area_px",
        ])

        for detection_index, detection in enumerate(detections):
            if detection_index not in detection_hits:
                writer.writerow([
                    f"{detection['lat']:.7f}",
                    f"{detection['lon']:.7f}",
                    f"{detection['z']:.3f}",
                    detection["area"],
                ])

    missed_path = (
        f"/app/data/ais_validation_{obs_id}_missed.csv"
    )

    with open(
        missed_path,
        "w",
        newline="",
        encoding="utf-8"
    ) as f:
        writer = csv.writer(f)

        writer.writerow([
            "mmsi",
            "lat",
            "lon",
            "length_m",
            "sog_kn",
        ])

        for vessel_index in searchable_indices:
            if vessel_index not in vessel_hits:
                vessel = vessels[vessel_index]

                writer.writerow([
                    vessel["mmsi"],
                    f"{vessel['lat']:.7f}",
                    f"{vessel['lon']:.7f}",
                    vessel["length"],
                    vessel["sog"],
                ])

    print("\nOutput files:")
    print("  Matched:", matched_path)
    print("  Unconfirmed detections:", unconfirmed_path)
    print("  Missed AIS vessels:", missed_path)

    print(
        "\nInterpretation: These are preliminary AIS associations "
        "under the stated time, mask, and spatial-gate assumptions. "
        "They are not independently measured detector precision "
        "or recall."
    )


if __name__ == "__main__":
    main()
