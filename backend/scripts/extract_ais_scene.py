"""Extracts NOAA AIS reports for one Sentinel-1 observation.

The time window comes from the scene mid-time in manifest.safe and the area from the
GeoTIFF GCP extent. Reads the NOAA daily archive (.csv.zst) from the web or a local file.

Run inside the backend container:
    python scripts/extract_ais_scene.py <observation_id> [--pol VV] [--minutes 5]
        [--margin 0.05] [--ais-file /app/data/ais/ais-2025-12-14.csv.zst]

Output: /app/data/ais_scene_<observation_id>.csv
"""
import argparse
import csv
import glob
import io
import os
import sys
import urllib.request
from datetime import timedelta

import rasterio
import zstandard

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import diagnose_sar_ais as dg
from app.database import SessionLocal
from app.models.observation import Observation

URL = "https://noaaocm.blob.core.windows.net/ais/csv2/csv{year}/ais-{date}.csv.zst"
REQUIRED = {"mmsi", "base_date_time", "longitude", "latitude"}


def open_source(source):
    if source.lower().startswith("http"):
        return urllib.request.urlopen(source, timeout=120)
    return open(source, "rb")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("observation_id", type=int)
    ap.add_argument("--pol", default="VV")
    ap.add_argument("--minutes", type=float, default=5.0)
    ap.add_argument("--margin", type=float, default=0.05)
    ap.add_argument("--ais-file", default=None,
                    help="local .csv.zst for the scene date (single-day windows only)")
    args = ap.parse_args()

    db = SessionLocal()
    try:
        obs = (
            db.query(Observation)
            .filter(Observation.observation_id == args.observation_id,
                    Observation.sensor_id == 2)
            .first()
        )
        if obs is None:
            sys.exit(f"Observation {args.observation_id} is not a Sentinel-1 observation.")
        scene_path, obs_id = obs.file_path, obs.observation_id
    finally:
        db.close()

    t_mid = dg.scene_mid_time(scene_path)
    lo = t_mid - timedelta(minutes=args.minutes)
    hi = t_mid + timedelta(minutes=args.minutes)
    t_lo, t_hi = lo.strftime("%Y-%m-%d %H:%M:%S"), hi.strftime("%Y-%m-%d %H:%M:%S")

    files = glob.glob(os.path.join(scene_path, "measurement", f"*-{args.pol.lower()}-*.tiff"))
    if not files:
        sys.exit(f"No {args.pol} measurement file in {scene_path}")

    with rasterio.open(files[0]) as src:
        gcps, _ = src.gcps
        if not gcps:
            sys.exit("The measurement file has no GCPs")
        min_lon = min(g.x for g in gcps) - args.margin
        max_lon = max(g.x for g in gcps) + args.margin
        min_lat = min(g.y for g in gcps) - args.margin
        max_lat = max(g.y for g in gcps) + args.margin

    days = sorted({lo.date(), hi.date()})
    if args.ais_file and len(days) > 1:
        sys.exit("The window spans two days; omit --ais-file so both daily files are read.")

    print("Scene mid time (UTC):", t_mid.isoformat())
    print("AIS window:", t_lo, "to", t_hi)
    print(f"Area: lon {min_lon:.3f} to {max_lon:.3f}, lat {min_lat:.3f} to {max_lat:.3f}")

    out = f"/app/data/ais_scene_{obs_id}.csv"
    total = in_window = kept = 0
    writer = None

    with open(out, "w", newline="", encoding="utf-8") as fout:
        for day in days:
            source = args.ais_file or URL.format(year=day.year, date=day.isoformat())
            print("Reading:", source)
            raw = open_source(source)
            try:
                stream = zstandard.ZstdDecompressor().stream_reader(raw)
                reader = csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8"))
                if not REQUIRED.issubset(reader.fieldnames or []):
                    sys.exit(f"Unexpected AIS columns: {reader.fieldnames}")
                if writer is None:
                    writer = csv.DictWriter(fout, fieldnames=reader.fieldnames)
                    writer.writeheader()

                for row in reader:
                    total += 1
                    ts = row["base_date_time"].replace("T", " ")[:19]
                    if not t_lo <= ts <= t_hi:
                        continue
                    in_window += 1
                    try:
                        lon, lat = float(row["longitude"]), float(row["latitude"])
                    except (TypeError, ValueError):
                        continue
                    if min_lon <= lon <= max_lon and min_lat <= lat <= max_lat:
                        writer.writerow(row)
                        kept += 1
                    if total % 5_000_000 == 0:
                        print(f"  {total:,} rows read; kept {kept:,}")
            finally:
                raw.close()

    print("\nTotal AIS rows read:", f"{total:,}")
    print("Rows in the time window:", f"{in_window:,}")
    print("Rows in the scene area and window:", f"{kept:,}")
    print("Output:", out)


if __name__ == "__main__":
    main()