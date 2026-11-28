"""Independent land/sea mask for a Sentinel-1 scene, built from a land-polygon file.

Compares it with the SAR-intensity mask in detect_ships_sar.py on the same AIS vessels.
Read-only: nothing is written to the database and detect_ships_sar.py is not changed.

Run inside the backend container:
    python scripts/land_mask_v2.py <observation_id> <ais_scene.csv> <land.geojson[.gz]>
        [--buffers 500 1000 2000] [--pol VV] [--sea-db DB]
"""
import argparse
import glob
import gzip
import json
import os
import sys

import numpy as np
import rasterio
import shapely
from PIL import Image
from scipy import ndimage as ndi
from shapely.geometry import box, shape
from shapely.ops import unary_union

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import detect_ships_sar as sar
import diagnose_sar_ais as dg
from app.database import SessionLocal
from app.models.observation import Observation

MIN_LEN = 30.0
BIG_LEN = 100.0


def load_land(path, bbox):
    opener = gzip.open if path.lower().endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("type") != "FeatureCollection":
        sys.exit("Expected a GeoJSON FeatureCollection")

    clip = box(*bbox)
    parts = []
    for feat in data["features"]:
        geom = shape(feat["geometry"])
        if not geom.is_valid:
            geom = geom.buffer(0)
        if geom.intersects(clip):
            part = geom.intersection(clip)
            if not part.is_empty:
                parts.append(part)

    if not parts:
        return None
    land = unary_union(parts)
    shapely.prepare(land)
    return land


def land_cells(grid, shape_c, land):
    """True where the centre of a coarse cell lies on land."""
    if land is None:
        return np.zeros(shape_c, bool)
    hc, wc = shape_c
    ii, jj = np.meshgrid(np.arange(hc), np.arange(wc), indexing="ij")
    lon, lat = sar.pixel_to_lonlat(
        grid, (ii.ravel() + 0.5) * sar.F, (jj.ravel() + 0.5) * sar.F
    )
    return shapely.contains_xy(land, lon, lat).reshape(shape_c)


def save_preview(valid, old, new, land, path, max_w=2600):
    def paint(sea, land_mask=None):
        img = np.zeros(sea.shape + (3,), np.uint8)
        img[valid] = (90, 60, 40)            # valid but not searched
        if land_mask is not None:
            img[land_mask] = (45, 45, 45)    # land by polygon
        img[sea] = (40, 120, 255)            # searched sea
        return img

    h, w = old.shape
    sheet = np.full((h, 2 * w + 8, 3), 255, np.uint8)
    sheet[:, :w] = paint(old)
    sheet[:, w + 8:] = paint(new, land)
    img = Image.fromarray(sheet)
    if img.width > max_w:
        k = max_w / img.width
        img = img.resize((max_w, max(1, round(img.height * k))), Image.NEAREST)
    img.save(path)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("observation_id", type=int)
    ap.add_argument("ais_csv")
    ap.add_argument("land_file")
    ap.add_argument("--pol", default="VV")
    ap.add_argument("--sea-db", type=float, default=None)
    ap.add_argument("--buffers", type=float, nargs="+", default=[500.0, 1000.0, 2000.0],
                    help="distance from land in metres below which water is not searched")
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

    files = glob.glob(os.path.join(scene_path, "measurement", f"*-{args.pol.lower()}-*.tiff"))
    if not files:
        sys.exit(f"No {args.pol} measurement file in {scene_path}")

    with rasterio.open(files[0]) as src:
        H, W = src.height, src.width
        grid = sar.load_gcp_grid(src)
        amp = sar.coarse_amplitude(src)
        old, thr = sar.sea_mask(src, args.sea_db)

    valid = amp > 0
    hc, wc = valid.shape
    print(f"SAR-intensity mask: threshold {thr:.1f}, sea share {old.mean():.0%} of coarse cells")

    _, _, glon, glat = grid
    bbox = (glon.min() - 0.3, glat.min() - 0.3, glon.max() + 0.3, glat.max() + 0.3)
    print("Loading land polygons...")
    land_geom = load_land(args.land_file, bbox)
    if land_geom is None:
        print("WARNING: no land polygon intersects this scene")
    land = land_cells(grid, (hc, wc), land_geom)
    print(f"Land by polygon: {land[valid].mean():.0%} of valid cells")

    sp_az, sp_rg = dg.pixel_spacing(grid)
    az_m, rg_m = float(np.median(sp_az)), float(np.median(sp_rg))
    if land.any():
        dist_m = ndi.distance_transform_edt(~land, sampling=(sar.F * az_m, sar.F * rg_m))
    else:
        dist_m = np.full(land.shape, np.inf)

    masks = {b: valid & ~land & (dist_m >= b) for b in args.buffers}
    first = masks[args.buffers[0]]

    # ---- AIS vessels ----
    t_mid = dg.scene_mid_time(scene_path)
    tracks = dg.read_ais(args.ais_csv, t_mid)
    to_pix = dg.make_linear(grid)

    vessels = []
    for mmsi, track in tracks.items():
        pos = dg.vessel_at(track, t_mid)
        if pos is not None:
            vessels.append((mmsi,) + tuple(pos))
    if not vessels:
        sys.exit("No AIS vessel has fixes around the scene time.")

    ids = [v[0] for v in vessels]
    lat = np.array([v[1] for v in vessels])
    lon = np.array([v[2] for v in vessels])
    sog = np.array([v[3] for v in vessels])
    length = np.array([v[4] for v in vessels])
    r, c = to_pix(lon, lat)

    inside = np.isfinite(r) & np.isfinite(c) & (r >= 0) & (r < H) & (c >= 0) & (c < W)
    ids = [m for m, k in zip(ids, inside) if k]
    lat, lon, sog, length, r, c = (a[inside] for a in (lat, lon, sog, length, r, c))
    vi = np.minimum((r // sar.F).astype(int), hc - 1)
    vj = np.minimum((c // sar.F).astype(int), wc - 1)

    long_ = np.isfinite(length) & (length >= MIN_LEN)
    huge = np.isfinite(length) & (length >= BIG_LEN)
    on_land = land[vi, vj]

    print(f"\nAIS vessels in the image: {len(ids)} (length >= {MIN_LEN:g} m: {int(long_.sum())})")
    print(f"  positions inside the land polygon: {int(on_land.sum())} "
          f"(>= {MIN_LEN:g} m: {int((on_land & long_).sum())})")

    print(f"\n{'mask':<30}{'sea share':>10}{'searched':>10}{'>=30 m':>8}{'>=100 m':>9}")
    table = [("SAR-intensity (current)", old)] + [
        (f"land polygon + {b:g} m", masks[b]) for b in args.buffers
    ]
    for name, m in table:
        f = m[vi, vj]
        print(f"{name:<30}{m.mean():>10.0%}{int(f.sum()):>10}"
              f"{int((f & long_).sum()):>8}{int((f & huge).sum()):>9}")

    edges = np.linspace(0, wc, 11).astype(int)
    print(f"\nSea share by column band (current / land polygon + {args.buffers[0]:g} m):")
    for a, b in zip(edges[:-1], edges[1:]):
        v = valid[:, a:b]
        if v.any():
            print(f"  columns {a * sar.F:>6}-{b * sar.F:<6} "
                  f"{old[:, a:b][v].mean():>5.0%}  {first[:, a:b][v].mean():>5.0%}")

    big = np.nonzero(huge)[0]
    print(f"\nVessels >= {BIG_LEN:g} m ({len(big)}); searched? current | "
          + " ".join(f"{b:g} m" for b in args.buffers))
    for k in big[np.argsort(-length[big])]:
        flags = " ".join("Y" if masks[b][vi[k], vj[k]] else "-" for b in args.buffers)
        print(f"  mmsi {ids[k]:>10} len {length[k]:>5.0f} m sog {sog[k]:>5.1f} kn "
              f"land {dist_m[vi[k], vj[k]] / 1000:>6.1f} km  "
              f"{'Y' if old[vi[k], vj[k]] else '-'} | {flags}")

    out = f"/app/data/land_mask_v2_{obs_id}.png"
    print("\nPreview (left: current mask, right: polygon mask, first buffer):",
          save_preview(valid, old, first, land, out))


if __name__ == "__main__":
    main()