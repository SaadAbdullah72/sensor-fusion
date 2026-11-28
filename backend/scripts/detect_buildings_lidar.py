"""Extracts buildings from a classified USGS 3DEP LAZ tile (class 6) and stores one point each.

Run inside the backend container:
    python scripts/detect_buildings_lidar.py <observation_id> [--min-area 25]
                                             [--min-points 2] [--preview] [--dry-run]
"""
import argparse
import os
import sys

import laspy # type: ignore[reportMissingImports]
import numpy as np # type: ignore[reportMissingImports]
import sqlalchemy as sa # type: ignore[reportMissingImports]
from PIL import Image, ImageDraw # type: ignore[reportMissingImports]
from pyproj import Transformer # type: ignore[reportMissingImports]
from scipy import ndimage as ndi # type: ignore[reportMissingImports]

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import SessionLocal
from app.models.observation import Observation

MODEL = "lidar-class6"
BUILDING_CLASS = 6
CONFIDENCE = 0.9          # provider classification, NOT a probability
CELL_M = 1.0              # grid cell size in metres
MAX_CELLS = 400_000_000   # safety limit for the raster
DEMO_BBOX = (-82.872, 27.919, -82.792, 27.999)  # lon/lat, for the printed count only


def read_building_points(path):
    xs, ys = [], []
    with laspy.open(path) as reader:
        header = reader.header
        crs = header.parse_crs()
        if crs is None:
            raise ValueError("No CRS in the LAS header")

        for pts in reader.chunk_iterator(2_000_000):
            mask = np.asarray(pts.classification) == BUILDING_CLASS
            if mask.any():
                xs.append(np.asarray(pts.x)[mask])
                ys.append(np.asarray(pts.y)[mask])

        mins, maxs = header.mins, header.maxs

    if not xs:
        raise ValueError("No class 6 (building) points in this file")

    return np.concatenate(xs), np.concatenate(ys), crs, mins, maxs


def save_preview(mask, cx, cy, path, max_side=1600):
    h, w = mask.shape
    img = Image.fromarray((mask[::-1] * 255).astype(np.uint8)).convert("RGB")
    scale = min(1.0, max_side / max(h, w))
    if scale < 1.0:
        img = img.resize((round(w * scale), round(h * scale)), Image.NEAREST)

    draw = ImageDraw.Draw(img)
    for x, y in zip(cx, cy):
        px, py = x * scale, (h - 1 - y) * scale
        draw.ellipse((px - 2, py - 2, px + 2, py + 2), outline=(255, 64, 64))

    img.save(path)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("observation_id", type=int)
    ap.add_argument("--min-area", type=float, default=25.0, help="smallest building in m2")
    ap.add_argument("--min-points", type=int, default=2, help="class 6 points needed per 1 m cell")
    ap.add_argument("--preview", action="store_true", help="save an image of the building mask")
    ap.add_argument("--dry-run", action="store_true", help="do not write to the database")
    args = ap.parse_args()

    db = SessionLocal()
    try:
        obs = (
            db.query(Observation)
            .filter(
                Observation.observation_id == args.observation_id,
                Observation.sensor_id == 3,
            )
            .first()
        )
        if obs is None:
            sys.exit(f"Observation {args.observation_id} is not a LiDAR observation.")

        print("Reading class 6 points (this can take a minute)...")
        x, y, crs, mins, maxs = read_building_points(obs.file_path)
        print(f"{len(x):,} building points")

        factor = 1.0
        try:
            factor = float(crs.axis_info[0].unit_conversion_factor) or 1.0
        except Exception:
            pass
        cell = CELL_M / factor  # cell size in CRS units
        print(f"CRS unit = {factor:.4f} m, cell = {cell:.4f} units")

        xmin, ymin = float(mins[0]), float(mins[1])
        W = int((float(maxs[0]) - xmin) / cell) + 1
        H = int((float(maxs[1]) - ymin) / cell) + 1
        if W * H > MAX_CELLS:
            sys.exit(f"Raster too large ({W} x {H} cells)")
        print(f"Grid {W} x {H} cells")

        ix = np.clip(((x - xmin) / cell).astype(np.int64), 0, W - 1)
        iy = np.clip(((y - ymin) / cell).astype(np.int64), 0, H - 1)
        counts = np.bincount(iy * W + ix, minlength=W * H).reshape(H, W)
        del x, y, ix, iy

        mask = counts >= args.min_points
        mask = ndi.binary_opening(mask, np.ones((3, 3), bool))

        labels, n = ndi.label(mask, np.ones((3, 3), bool))
        idx = np.arange(1, n + 1)
        areas = ndi.sum(mask, labels, idx) * CELL_M * CELL_M
        keep = areas >= args.min_area
        centres = np.array(ndi.center_of_mass(mask, labels, idx))[keep]
        areas = areas[keep]
        print(f"{n} blobs, {len(areas)} buildings >= {args.min_area:g} m2")
        if not len(areas):
            sys.exit("No buildings found.")

        cy, cx = centres[:, 0], centres[:, 1]
        east = xmin + (cx + 0.5) * cell
        north = ymin + (cy + 0.5) * cell
        lon, lat = Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform(east, north)
        lon, lat = np.asarray(lon), np.asarray(lat)

        w, s, e, n_ = DEMO_BBOX
        in_demo = int(((lon >= w) & (lon <= e) & (lat >= s) & (lat <= n_)).sum())
        print(f"Area range {areas.min():.0f} to {areas.max():.0f} m2, median {np.median(areas):.0f} m2")
        print(f"Buildings inside the demo bbox: {in_demo}")
        print(f"First: lat={lat[0]:.5f} lon={lon[0]:.5f}")

        if args.preview:
            print("Preview:", save_preview(
                mask, cx, cy, f"/app/data/lidar_buildings_{obs.observation_id}.png"))

        if args.dry_run:
            print("Dry run: database untouched.")
            return

        db.execute(
            sa.text("DELETE FROM detections WHERE observation_id = :o AND model = :m"),
            {"o": obs.observation_id, "m": MODEL},
        )
        db.execute(
            sa.text(
                """
                INSERT INTO detections
                    (observation_id, class_name, confidence, location, model)
                VALUES (:o, 'building', :c, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326), :m)
                """
            ),
            [
                {"o": obs.observation_id, "c": CONFIDENCE,
                 "lon": float(a), "lat": float(b), "m": MODEL}
                for a, b in zip(lon, lat)
            ],
        )
        db.commit()
        print(f"Stored {len(lon)} buildings for observation {obs.observation_id}.")
    finally:
        db.close()


if __name__ == "__main__":
    main()