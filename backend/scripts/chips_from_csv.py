"""Contact sheet of image chips around the points in a CSV (columns lat, lon).

Run inside the backend container:
    python scripts/chips_from_csv.py <observation_id> <csv> [--out PNG] [--pol VV]
        [--half-m 600] [--limit 36] [--skip 0] [--cols 6] [--min-length 100]

Works with ais_validation_<id>_unconfirmed.csv and ais_validation_<id>_missed.csv.
Chips are in radar geometry (rows = azimuth, vertical; columns = range, horizontal).
The yellow ring has a 250 m radius around the CSV point; for moving vessels the image
position can be displaced along the azimuth (vertical) axis.
"""
import argparse
import csv
import glob
import os
import sys

import numpy as np
import rasterio
from PIL import Image, ImageDraw
from rasterio.windows import Window

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import detect_ships_sar as sar
import diagnose_sar_ais as dg
from app.database import SessionLocal
from app.models.observation import Observation

CELL = 224
RING_M = 250.0


def scalar(x):
    return float(np.asarray(x).reshape(-1)[0])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("observation_id", type=int)
    ap.add_argument("csv_file")
    ap.add_argument("--pol", default="VV")
    ap.add_argument("--out", default=None)
    ap.add_argument("--half-m", type=float, default=600.0)
    ap.add_argument("--limit", type=int, default=36)
    ap.add_argument("--skip", type=int, default=0)
    ap.add_argument("--cols", type=int, default=6)
    ap.add_argument("--min-length", type=float, default=0.0,
                    help="keep only rows whose length_m is at least this")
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
        scene_path = obs.file_path
    finally:
        db.close()

    files = glob.glob(os.path.join(scene_path, "measurement", f"*-{args.pol.lower()}-*.tiff"))
    if not files:
        sys.exit(f"No {args.pol} measurement file in {scene_path}")

    with open(args.csv_file, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    def long_enough(row):
        if args.min_length <= 0 or "length_m" not in row:
            return True
        try:
            return float(row["length_m"]) >= args.min_length
        except ValueError:
            return False

    rows = [r for r in rows if long_enough(r)][args.skip:args.skip + args.limit]
    if not rows:
        sys.exit("No rows to show.")

    out = args.out or f"/app/data/chips_{args.observation_id}_" \
                      f"{os.path.splitext(os.path.basename(args.csv_file))[0]}.png"

    with rasterio.open(files[0]) as src:
        grid = sar.load_gcp_grid(src)
        to_pix = dg.make_linear(grid)
        sp_az, sp_rg = dg.pixel_spacing(grid)
        az_m, rg_m = float(np.median(sp_az)), float(np.median(sp_rg))
        h_az, h_rg = int(args.half_m / az_m), int(args.half_m / rg_m)
        ring = int(CELL / 2 * RING_M / args.half_m)

        cols = args.cols
        sheet = Image.new(
            "RGB", (cols * CELL, int(np.ceil(len(rows) / cols)) * CELL), (27, 33, 43)
        )
        draw = ImageDraw.Draw(sheet)

        for i, row in enumerate(rows):
            try:
                lat, lon = float(row["lat"]), float(row["lon"])
            except (KeyError, ValueError):
                continue

            r, c = to_pix(lon, lat)
            r, c = scalar(r), scalar(c)
            if not (np.isfinite(r) and np.isfinite(c)):
                continue

            a = src.read(
                1,
                window=Window(int(round(c)) - h_rg, int(round(r)) - h_az, 2 * h_rg, 2 * h_az),
                boundless=True,
                fill_value=0,
            ).astype(np.float32)

            ok = a > 0
            db = 20 * np.log10(np.maximum(a, 1))
            lo, hi = np.percentile(db[ok], [5, 99.9]) if ok.any() else (0.0, 1.0)
            img = Image.fromarray(
                (np.clip((db - lo) / (hi - lo + 1e-6), 0, 1) * 255).astype(np.uint8)
            ).resize((CELL, CELL), Image.NEAREST).convert("RGB")

            m = CELL // 2
            ImageDraw.Draw(img).ellipse(
                (m - ring, m - ring, m + ring, m + ring), outline=(255, 235, 59), width=1
            )

            x, y = (i % cols) * CELL, (i // cols) * CELL
            sheet.paste(img, (x, y))

            if "mmsi" in row:
                label = f"{row['mmsi']} {row.get('length_m', '')}m {row.get('sog_kn', '')}kn"
            else:
                label = f"#{args.skip + i} z={row.get('z', '')} {row.get('area_px', '')}px"
            draw.rectangle((x, y, x + 190, y + 12), fill=(0, 0, 0))
            draw.text((x + 2, y + 1), label[:34], fill=(255, 255, 255))

    sheet.save(out)
    print("Wrote:", out)


if __name__ == "__main__":
    main()