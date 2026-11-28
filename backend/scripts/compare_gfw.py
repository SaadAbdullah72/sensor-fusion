"""Compares our SAR ship detections with Global Fishing Watch (GFW) Sentinel-1 detections
of the same scene. GFW is an independent pipeline: agreement is corroboration, not ground
truth, and GFW targets larger (industrial) vessels.

Run inside the backend container:
    python scripts/compare_gfw.py <observation_id> <gfw .csv or .tsv>
        [--land-file /app/data/ref/ne_10m_land.geojson] [--land-buffer-m 2000]
        [--k 7] [--min-z 8.5] [--radius-m 250]
        [--matched-csv /app/data/ais_validation_<id>_matched.csv]
"""
import argparse
import csv
import glob
import os
import sys

import numpy as np
import rasterio
from scipy.optimize import linear_sum_assignment

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import detect_ships_sar as sar
import diagnose_sar_ais as dg
from app.database import SessionLocal
from app.models.observation import Observation

BIG = 1e12


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return float("nan")


def read_gfw(path, parts):
    rows, seen = [], set()
    with open(path, newline="", encoding="utf-8-sig") as f:
        head = f.readline()
        f.seek(0)
        delim = "\t" if head.count("\t") > head.count(",") else ","
        reader = csv.DictReader(f, delimiter=delim)
        missing = {"scene_id", "lat", "lon"} - set(reader.fieldnames or [])
        if missing:
            sys.exit(f"GFW file lacks columns {sorted(missing)}. Header: {reader.fieldnames}")

        for row in reader:
            sid = (row["scene_id"] or "").strip()
            seen.add(sid)
            p = sid.split("_")
            if len(p) < 6 or p[4] != parts[4] or p[5] != parts[5]:
                continue
            lat, lon = num(row["lat"]), num(row["lon"])
            if not (np.isfinite(lat) and np.isfinite(lon)):
                continue
            rows.append({
                "lat": lat, "lon": lon,
                "length": num(row.get("length_m")),
                "mmsi": (row.get("mmsi") or "").strip(),
                "presence": num(row.get("presence_score")),
                "category": (row.get("matched_category") or "").strip(),
            })
    return rows, seen


def dist_matrix(lat1, lon1, lat2, lon2):
    mid = np.radians(np.concatenate([lat1, lat2]).mean())
    dy = (lat1[:, None] - lat2[None, :]) * 110540.0
    dx = (lon1[:, None] - lon2[None, :]) * 111320.0 * np.cos(mid)
    return np.hypot(dx, dy)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("observation_id", type=int)
    ap.add_argument("gfw_file")
    ap.add_argument("--pol", default="VV")
    ap.add_argument("--land-file", default=None)
    ap.add_argument("--land-buffer-m", type=float, default=2000.0)
    ap.add_argument("--sea-db", type=float, default=None)
    ap.add_argument("--k", type=float, default=7.0)
    ap.add_argument("--min-z", type=float, default=8.5)
    ap.add_argument("--radius-m", type=float, default=250.0)
    ap.add_argument("--matched-csv", default=None)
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

    scene_name = os.path.basename(scene_path.rstrip("/"))
    if scene_name.upper().endswith(".SAFE"):
        scene_name = scene_name[:-5]
    parts = scene_name.split("_")

    gfw, seen = read_gfw(args.gfw_file, parts)
    print("Scene:", scene_name)
    if not gfw:
        print(f"No GFW rows for this scene. The file has {len(seen)} scene ids, for example:")
        for sid in sorted(seen)[:10]:
            print("  ", sid)
        sys.exit(1)

    n_matched_gfw = sum(1 for g in gfw if g["mmsi"])
    print(f"GFW detections in this scene: {len(gfw)} "
          f"(with an mmsi: {n_matched_gfw}, without: {len(gfw) - n_matched_gfw})")

    files = glob.glob(os.path.join(scene_path, "measurement", f"*-{args.pol.lower()}-*.tiff"))
    if not files:
        sys.exit(f"No {args.pol} measurement file in {scene_path}")

    with rasterio.open(files[0]) as src:
        H, W = src.height, src.width
        grid = sar.load_gcp_grid(src)
        sea, mask_text = sar.build_sea_mask(
            src, grid, args.land_file, args.land_buffer_m, args.sea_db
        )
        print(mask_text)
        dets = [d for d in sar.find_ships(src, sea, args.k) if d["z"] >= args.min_z]

    if dets:
        lon, lat = sar.pixel_to_lonlat(
            grid,
            np.array([d["row"] for d in dets]),
            np.array([d["col"] for d in dets]),
        )
        for d, x, y in zip(dets, lon, lat):
            d["lon"], d["lat"] = float(x), float(y)

    ais_pts = []
    if args.matched_csv:
        with open(args.matched_csv, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                try:
                    ais_pts.append((float(row["sar_lat"]), float(row["sar_lon"])))
                except (KeyError, ValueError):
                    pass
    for d in dets:
        d["ais"] = any(
            abs(d["lat"] - a) * 110540.0 < 30
            and abs(d["lon"] - b) * 111320.0 * np.cos(np.radians(a)) < 30
            for a, b in ais_pts
        )

    g_lat = np.array([g["lat"] for g in gfw])
    g_lon = np.array([g["lon"] for g in gfw])
    gr, gc = dg.make_linear(grid)(g_lon, g_lat)
    in_img = np.isfinite(gr) & np.isfinite(gc) & (gr >= 0) & (gr < H) & (gc >= 0) & (gc < W)
    in_sea = np.zeros(len(gfw), bool)
    idx = np.nonzero(in_img)[0]
    hc, wc = sea.shape
    in_sea[idx] = sea[
        np.minimum((gr[idx] // sar.F).astype(int), hc - 1),
        np.minimum((gc[idx] // sar.F).astype(int), wc - 1),
    ]

    print(f"\nOur detections: {len(dets)} (k={args.k:g}, min-z={args.min_z:g})")
    print(f"GFW detections inside the image: {int(in_img.sum())}; "
          f"inside our searched mask: {int(in_sea.sum())}")

    pairs = []
    if dets and len(gfw):
        d_lat = np.array([d["lat"] for d in dets])
        d_lon = np.array([d["lon"] for d in dets])
        dist = dist_matrix(d_lat, d_lon, g_lat, g_lon)
        cost = np.where(dist <= args.radius_m, dist, BIG)
        ri, ci = linear_sum_assignment(cost)
        pairs = [(int(i), int(j), float(dist[i, j]))
                 for i, j in zip(ri, ci) if cost[i, j] < BIG]

    d_hit = {i for i, _, _ in pairs}
    g_hit = {j for _, j, _ in pairs}

    print(f"\nOne-to-one pairs within {args.radius_m:g} m: {len(pairs)}")
    if pairs:
        offs = [p[2] for p in pairs]
        print(f"  position difference: median {np.median(offs):.0f} m, "
              f"90th percentile {np.percentile(offs, 90):.0f} m")

    print(f"\nOur detections corroborated by a GFW detection: {len(d_hit)}/{len(dets)}")
    if ais_pts:
        a_idx = [i for i, d in enumerate(dets) if d["ais"]]
        n_idx = [i for i, d in enumerate(dets) if not d["ais"]]
        print(f"  AIS-matched ours:     {sum(i in d_hit for i in a_idx)}/{len(a_idx)} corroborated")
        print(f"  not AIS-matched ours: {sum(i in d_hit for i in n_idx)}/{len(n_idx)} corroborated")
    uncorr = [d for i, d in enumerate(dets) if i not in d_hit]
    print(f"  not corroborated by GFW: {len(uncorr)} "
          "(small boats are expected here, because GFW targets larger vessels)")

    missed = [j for j in range(len(gfw)) if in_sea[j] and j not in g_hit]
    print(f"\nGFW detections inside our searched mask that we did not find: {len(missed)}")
    for lo, hi, name in [(100, 1e9, ">= 100 m"), (50, 100, "50-100 m")]:
        sel = [j for j in missed if np.isfinite(gfw[j]["length"]) and lo <= gfw[j]["length"] < hi]
        print(f"  {name:>9}: {len(sel)} (with mmsi: {sum(1 for j in sel if gfw[j]['mmsi'])})")
    rest = [j for j in missed if not (np.isfinite(gfw[j]["length"]) and gfw[j]["length"] >= 50)]
    print(f"  < 50 m or unknown length: {len(rest)}")
    print(f"GFW detections outside our searched mask (not evaluated): "
          f"{int((in_img & ~in_sea).sum())}; outside the image: {int((~in_img).sum())}")

    out_a = f"/app/data/gfw_compare_{obs_id}_ours_not_corroborated.csv"
    with open(out_a, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["lat", "lon", "z", "area_px", "ais_matched"])
        for d in uncorr:
            w.writerow([f"{d['lat']:.6f}", f"{d['lon']:.6f}", f"{d['z']:.1f}", d["area"], d["ais"]])

    out_b = f"/app/data/gfw_compare_{obs_id}_gfw_not_found.csv"
    with open(out_b, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["lat", "lon", "length_m", "mmsi", "presence_score", "matched_category"])
        for j in sorted(missed, key=lambda j: -(gfw[j]["length"] if np.isfinite(gfw[j]["length"]) else 0)):
            g = gfw[j]
            w.writerow([f"{g['lat']:.6f}", f"{g['lon']:.6f}", g["length"], g["mmsi"],
                        g["presence"], g["category"]])

    print("\nWrote:", out_a)
    print("Wrote:", out_b)


if __name__ == "__main__":
    main()