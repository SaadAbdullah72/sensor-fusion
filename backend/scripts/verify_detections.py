"""Evidence-based verification of SAR ship detections (no manual labelling).

Per detection, the first source that applies decides the status:
    ais_gfw_conflict       matched to an AIS vessel, but the GFW detections nearby carry other MMSIs
    ais_confirmed          matched to an AIS vessel (time-interpolated, SAR-geometry gates)
    gfw_corroborated       a Global Fishing Watch Sentinel-1 detection lies within --gfw-radius-m
    fixed_object_candidate the same spot was detected in another Sentinel-1 scene
    unverified             none of the above (NOT the same as a false alarm)

Stores the detections (model zscore-s1) and one detection_evidence row per detection.

Run inside the backend container:
    python scripts/verify_detections.py <observation_id>
        --land-file /app/data/ref/ne_10m_land.geojson [--land-buffer-m 2000]
        [--ais /app/data/ais_scene_<id>.csv] [--gfw /app/data/ref/<gfw file>]
        [--k 7] [--min-z 8.5] [--dry-run]
"""
import argparse
import csv
import glob
import os
import re
import sys
from collections import Counter

import numpy as np
import rasterio
import sqlalchemy as sa
from scipy.optimize import linear_sum_assignment

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import detect_ships_sar as sar
import validate_ships_ais as va
from app.database import SessionLocal
from app.models.observation import Observation

BIG = 1e12
REPEAT_RADIUS_M = 150.0
STATUSES = ("ais_confirmed", "ais_gfw_conflict", "gfw_corroborated",
            "fixed_object_candidate", "unverified")


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return float("nan")


def assign(cost):
    if cost.size == 0:
        return []
    ri, ci = linear_sum_assignment(cost)
    return [(int(i), int(j)) for i, j in zip(ri, ci) if cost[i, j] < BIG]


def dist_m(lat1, lon1, lat2, lon2):
    mid = np.radians(np.mean(np.concatenate([lat1, lat2])))
    dy = (lat1[:, None] - lat2[None, :]) * 110540.0
    dx = (lon1[:, None] - lon2[None, :]) * 111320.0 * np.cos(mid)
    return np.hypot(dx, dy)


def read_gfw(path, tokens):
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
            if len(seen) < 5000:
                seen.add(sid)
            if not all(t in sid for t in tokens):
                continue
            lat, lon = num(row["lat"]), num(row["lon"])
            if np.isfinite(lat) and np.isfinite(lon):
                rows.append({"lat": lat, "lon": lon,
                             "length": num(row.get("length_m")),
                             "mmsi": (row.get("mmsi") or "").strip()})
    return rows, seen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("observation_id", type=int)
    ap.add_argument("--pol", default="VV")
    ap.add_argument("--land-file", default=None)
    ap.add_argument("--land-buffer-m", type=float, default=2000.0)
    ap.add_argument("--sea-db", type=float, default=None)
    ap.add_argument("--k", type=float, default=7.0)
    ap.add_argument("--min-z", type=float, default=8.5)
    ap.add_argument("--ais", default=None)
    ap.add_argument("--gfw", default=None)
    ap.add_argument("--gfw-radius-m", type=float, default=250.0)
    ap.add_argument("--dry-run", action="store_true")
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
        others = [
            r[0] for r in db.query(Observation.observation_id)
            .filter(Observation.sensor_id == 2, Observation.observation_id != obs_id)
        ]
    finally:
        db.close()

    scene_name = os.path.basename(scene_path.rstrip("/"))
    tokens = re.findall(r"\d{8}T\d{6}", scene_name)[:2]

    files = glob.glob(os.path.join(scene_path, "measurement", f"*-{args.pol.lower()}-*.tiff"))
    if not files:
        sys.exit(f"No {args.pol} measurement file in {scene_path}")

    # ---------------- detection ----------------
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
            d["conf"] = round(float(np.clip(d["z"] / (2 * args.k), 0.5, 0.99)), 2)

    print(f"\nDetections: {len(dets)} (k={args.k:g}, min-z={args.min_z:g})")

    hc, wc = sea.shape
    to_pix = va.lonlat_to_pixel(grid)

    def in_sea_at(row, col):
        return bool(sea[min(int(row) // sar.F, hc - 1), min(int(col) // sar.F, wc - 1)])

    def in_image(row, col):
        return np.isfinite(row) and np.isfinite(col) and 0 <= row < H and 0 <= col < W

    # ---------------- AIS ----------------
    ais_by_det = {}
    if args.ais:
        t_mid = va.scene_mid_time(scene_path)
        _, _, glon, glat = grid
        zone = (float(glon.min()) - 0.05, float(glat.min()) - 0.05,
                float(glon.max()) + 0.05, float(glat.max()) + 0.05)
        tracks = va.read_ais(args.ais, t_mid, zone)

        vessels = []
        for mmsi, track in tracks.items():
            pos = va.vessel_at(track, t_mid)
            if pos is None:
                continue
            lat, lon, sog, length = pos
            row, col = to_pix(lon, lat)
            if in_image(row, col):
                vessels.append({"mmsi": mmsi, "sog": sog, "length": length,
                                "row": row, "col": col, "in_sea": in_sea_at(row, col)})

        cost = np.full((len(vessels), len(dets)), BIG)
        for i, v in enumerate(vessels):
            speed = 0.0 if not np.isfinite(v["sog"]) else v["sog"] * va.KNOT_TO_MS
            gate_az = va.AZ_BASE_M + va.AZ_PER_MS * speed
            for j, d in enumerate(dets):
                dr = (d["row"] - v["row"]) * va.PIX_M
                dc = (d["col"] - v["col"]) * va.PIX_M
                if abs(dc) <= va.RANGE_TOL_M and abs(dr) <= gate_az:
                    cost[i, j] = float(np.hypot(dr, dc))

        pairs = assign(cost)
        ais_by_det = {j: dict(vessels[i], offset_m=float(cost[i, j])) for i, j in pairs}
        hit = {i for i, _ in pairs}

        print(f"\nAIS vessels in the image: {len(vessels)}; "
              f"inside the searched mask: {sum(v['in_sea'] for v in vessels)}")
        print("AIS recall inside the searched mask, by length (AIS-equipped vessels only):")
        for lo, hi, name in va.LENGTH_BINS:
            idx = [i for i, v in enumerate(vessels)
                   if v["in_sea"] and np.isfinite(v["length"]) and lo <= v["length"] < hi]
            print(f"  {name:>9}: {sum(i in hit for i in idx)}/{len(idx)}")

        stat = [v["offset_m"] for v in ais_by_det.values()
                if np.isfinite(v["sog"]) and v["sog"] < 0.5]
        mov = [v["offset_m"] for v in ais_by_det.values()
               if np.isfinite(v["sog"]) and v["sog"] >= 0.5]
        for name, arr in (("stationary", stat), ("moving", mov)):
            if arr:
                print(f"  AIS-matched {name}: n={len(arr)}, offset median {np.median(arr):.0f} m, "
                      f"90th pct {np.percentile(arr, 90):.0f} m, max {max(arr):.0f} m")

    # ---------------- GFW ----------------
    gfw_by_det, gfw_missed, near_gfw_mmsi = {}, [], {}
    if args.gfw:
        gfw, seen = read_gfw(args.gfw, tokens)
        if not gfw:
            print(f"\nNo GFW rows for this scene (start/stop {tokens}). "
                  f"The file holds {len(seen)}+ scene ids, for example:")
            for sid in sorted(seen)[:5]:
                print("  ", sid)
        else:
            g_lat = np.array([g["lat"] for g in gfw])
            g_lon = np.array([g["lon"] for g in gfw])
            cost = np.full((len(dets), len(gfw)), BIG)
            if dets:
                dm = dist_m(np.array([d["lat"] for d in dets]),
                            np.array([d["lon"] for d in dets]), g_lat, g_lon)
                cost = np.where(dm <= args.gfw_radius_m, dm, BIG)
            pairs = assign(cost)
            gfw_by_det = {i: gfw[j] for i, j in pairs}
            g_hit = {j for _, j in pairs}

            if dets:
                for i in range(len(dets)):
                    near_gfw_mmsi[i] = {
                        gfw[k]["mmsi"] for k in np.nonzero(dm[i] <= args.gfw_radius_m)[0]
                        if gfw[k]["mmsi"]
                    }

            for j, g in enumerate(gfw):
                row, col = to_pix(g["lon"], g["lat"])
                if in_image(row, col) and in_sea_at(row, col) and j not in g_hit:
                    gfw_missed.append(g)

            print(f"\nGFW detections for this scene: {len(gfw)}; "
                  f"inside our searched mask but not found by us: {len(gfw_missed)}")
            for lo, hi, name in [(100, 1e9, ">= 100 m"), (50, 100, "50-100 m")]:
                n = sum(1 for g in gfw_missed if np.isfinite(g["length"]) and lo <= g["length"] < hi)
                print(f"  {name:>9}: {n}")

    # ---------------- repeat test + write ----------------
    db = SessionLocal()
    try:
        repeats = {}
        if others:
            for j, d in enumerate(dets):
                n = db.execute(
                    sa.text(
                        """
                        SELECT count(DISTINCT observation_id) FROM detections
                        WHERE class_name = 'ship'
                          AND observation_id = ANY(CAST(:ids AS integer[]))
                          AND ST_DWithin(
                                CAST(location AS geography),
                                CAST(ST_SetSRID(ST_MakePoint(:lon, :lat), 4326) AS geography),
                                :r)
                        """
                    ),
                    {"ids": others, "lon": d["lon"], "lat": d["lat"], "r": REPEAT_RADIUS_M},
                ).scalar()
                repeats[j] = int(n or 0)

        for j, d in enumerate(dets):
            near = near_gfw_mmsi.get(j, set())
            if j in ais_by_det:
                if near and ais_by_det[j]["mmsi"] not in near:
                    d["status"] = "ais_gfw_conflict"
                else:
                    d["status"] = "ais_confirmed"
            elif j in gfw_by_det:
                d["status"] = "gfw_corroborated"
            elif repeats.get(j, 0) > 0:
                d["status"] = "fixed_object_candidate"
            else:
                d["status"] = "unverified"
            d["ais"] = ais_by_det.get(j)
            d["gfw"] = gfw_by_det.get(j)
            d["near"] = near
            d["repeats"] = repeats.get(j, 0)

        counts = Counter(d["status"] for d in dets)
        print("\nSTATUS OF OUR DETECTIONS:")
        for name in STATUSES:
            print(f"  {name:<24} {counts.get(name, 0)}")
        print(f"  (other Sentinel-1 scenes used for the repeat test: {others or 'none'})")

        out = f"/app/data/verify_{obs_id}.csv"
        with open(out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["lat", "lon", "z", "area_px", "status",
                        "ais_mmsi", "ais_length_m", "ais_offset_m",
                        "gfw_mmsi", "gfw_length_m", "gfw_near_mmsis", "repeats_in_scenes"])
            for d in sorted(dets, key=lambda d: -d["z"]):
                a, g = d["ais"], d["gfw"]
                w.writerow([f"{d['lat']:.6f}", f"{d['lon']:.6f}", f"{d['z']:.1f}", d["area"],
                            d["status"],
                            a["mmsi"] if a else "", a["length"] if a else "",
                            f"{a['offset_m']:.0f}" if a else "",
                            g["mmsi"] if g else "", g["length"] if g else "",
                            ";".join(sorted(d["near"])), d["repeats"]])
        print("Wrote:", out)

        if args.dry_run:
            print("Dry run: database untouched.")
            return

        db.execute(
            sa.text("DELETE FROM detections WHERE observation_id = :o AND model IN (:m, :legacy)"),
            {"o": obs_id, "m": sar.MODEL, "legacy": sar.LEGACY_MODELS[0]},
        )
        for d in dets:
            det_id = db.execute(
                sa.text(
                    """
                    INSERT INTO detections (observation_id, class_name, confidence, location, model)
                    VALUES (:o, 'ship', :c, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326), :m)
                    RETURNING id
                    """
                ),
                {"o": obs_id, "c": d["conf"], "lon": d["lon"], "lat": d["lat"], "m": sar.MODEL},
            ).scalar()
            a, g = d["ais"], d["gfw"]
            db.execute(
                sa.text(
                    """
                    INSERT INTO detection_evidence
                        (detection_id, status, ais_mmsi, ais_length_m, ais_offset_m,
                         gfw_mmsi, gfw_length_m, gfw_near_mmsis, repeats_in_scenes,
                         z_score, area_px)
                    VALUES (:id, :s, :am, :al, :ao, :gm, :gl, :gn, :rp, :z, :ar)
                    """
                ),
                {"id": det_id, "s": d["status"],
                 "am": a["mmsi"] if a else None,
                 "al": a["length"] if a and np.isfinite(a["length"]) else None,
                 "ao": a["offset_m"] if a else None,
                 "gm": g["mmsi"] if g and g["mmsi"] else None,
                 "gl": g["length"] if g and np.isfinite(g["length"]) else None,
                 "gn": ";".join(sorted(d["near"])) or None,
                 "rp": d["repeats"],
                 "z": float(d["z"]),
                 "ar": int(d["area"])},
            )
        db.commit()
        print(f"Stored {len(dets)} ships with evidence for observation {obs_id}.")
    finally:
        db.close()


if __name__ == "__main__":
    main()