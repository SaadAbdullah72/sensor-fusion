"""Read-only diagnostics for one Sentinel-1 scene and its AIS extract.

A. At which sea-mask stage are AIS vessels lost?
B. Do two georeferencing methods agree, and what is the real pixel spacing?
C. Is each AIS vessel visible in the image at all, independent of the detector?

Run inside the backend container:
    python scripts/diagnose_sar_ais.py <observation_id> <ais_scene.csv> [--pol VV] [--sea-db DB]
"""
import argparse
import csv
import glob
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import numpy as np  # type: ignore[import-not-found]
import rasterio # type: ignore[import-not-found]
from pyproj import Geod # type: ignore[import-not-found]
from rasterio.windows import Window # type: ignore[import-not-found]
from scipy import ndimage as ndi # type: ignore[import-not-found]
from scipy.interpolate import LinearNDInterpolator # type: ignore[import-not-found]

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import detect_ships_sar as sar
from app.database import SessionLocal
from app.models.observation import Observation

WINDOW = timedelta(minutes=10)
MAX_GAP_S = 300
GEOD = Geod(ellps="WGS84")
HH, HW = 110, 30      # visibility window half size in pixels (rows x cols)
SH, SW = 30, 30       # small window used to measure position offsets
MIN_LEN = 30.0        # shorter vessels are not evaluated for visibility
N_NULL = 300          # random open-sea windows for the null distribution
CLEAN = 0.95          # share of a window that must be open water


def num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return float("nan")


def parse_t(s):
    t = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    return t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)


def scene_mid_time(scene_path):
    with open(os.path.join(scene_path, "manifest.safe")) as f:
        text = f.read()
    a = re.search(r"<safe:startTime>([^<]+)</safe:startTime>", text).group(1)
    b = re.search(r"<safe:stopTime>([^<]+)</safe:stopTime>", text).group(1)
    t0 = datetime.fromisoformat(a).replace(tzinfo=timezone.utc)
    t1 = datetime.fromisoformat(b).replace(tzinfo=timezone.utc)
    return t0 + (t1 - t0) / 2


def read_ais(path, t_mid):
    lo, hi = t_mid - WINDOW, t_mid + WINDOW
    tracks = {}
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        need = {"mmsi", "base_date_time", "latitude", "longitude", "sog", "length"}
        missing = need - set(reader.fieldnames or [])
        if missing:
            sys.exit(f"AIS file lacks columns {sorted(missing)}. Header: {reader.fieldnames}")
        for row in reader:
            try:
                t = parse_t(row["base_date_time"])
                lat, lon = float(row["latitude"]), float(row["longitude"])
            except ValueError:
                continue
            if not lo <= t <= hi:
                continue
            sog = num(row["sog"])
            sog = float("nan") if sog >= 102 else sog       # 102.3 = not available
            tracks.setdefault(row["mmsi"], []).append((t, lat, lon, sog, num(row["length"])))
    return tracks


def vessel_at(track, t_mid):
    track = sorted(track, key=lambda p: p[0])
    before = [p for p in track if p[0] <= t_mid]
    after = [p for p in track if p[0] >= t_mid]
    if not before or not after:
        return None
    p, q = before[-1], after[0]
    if (t_mid - p[0]).total_seconds() > MAX_GAP_S or (q[0] - t_mid).total_seconds() > MAX_GAP_S:
        return None
    span = (q[0] - p[0]).total_seconds()
    a = 0.0 if span == 0 else (t_mid - p[0]).total_seconds() / span
    sogs = [x for x in (p[3], q[3]) if x == x]
    lengths = [x[4] for x in track if x[4] == x[4] and x[4] > 0]
    return (
        p[1] + a * (q[1] - p[1]),
        p[2] + a * (q[2] - p[2]),
        sum(sogs) / len(sogs) if sogs else float("nan"),
        max(lengths) if lengths else float("nan"),
    )


def pixel_spacing(grid):
    rows, cols, lon, lat = grid
    along_range, along_az = [], []
    for i in range(len(rows)):
        for j in range(len(cols) - 1):
            d = GEOD.inv(lon[i, j], lat[i, j], lon[i, j + 1], lat[i, j + 1])[2]
            along_range.append(d / (cols[j + 1] - cols[j]))
    for i in range(len(rows) - 1):
        for j in range(len(cols)):
            d = GEOD.inv(lon[i, j], lat[i, j], lon[i + 1, j], lat[i + 1, j])[2]
            along_az.append(d / (rows[i + 1] - rows[i]))
    return along_az, along_range


def make_linear(grid):
    rows, cols, lon, lat = grid
    rr, cc = np.meshgrid(rows, cols, indexing="ij")
    pts = np.column_stack([lon.ravel(), lat.ravel()])
    f_row = LinearNDInterpolator(pts, rr.ravel().astype(float))
    f_col = LinearNDInterpolator(pts, cc.ravel().astype(float))
    return lambda lo, la: (np.asarray(f_row(lo, la), float), np.asarray(f_col(lo, la), float))


def make_tps(src):
    try:
        from importlib import import_module

        GCPTransformer = import_module("rasterio.transform").GCPTransformer
    except ImportError:
        return None
    transformer = GCPTransformer(src.gcps[0], tps=True)

    def f(lo, la):
        r, c = transformer.rowcol(lo, la, op=lambda v: v)
        return np.asarray(r, float), np.asarray(c, float)

    return f


def clean_fraction(mask, r, c):
    a, b = max(0, int(r - HH) // sar.F), min(mask.shape[0], int(r + HH) // sar.F + 1)
    x, y = max(0, int(c - HW) // sar.F), min(mask.shape[1], int(c + HW) // sar.F + 1)
    return float(mask[a:b, x:y].mean()) if b > a and y > x else 0.0


def peaks(src, r, c):
    """Peak robust z in the big and the small window around (r, c); None if mostly empty."""
    r0, c0 = int(round(r)) - HH, int(round(c)) - HW
    a = src.read(
        1, window=Window(c0, r0, 2 * HW + 1, 2 * HH + 1), boundless=True, fill_value=0
    ).astype(np.float32)
    ok = a > 0
    if ok.mean() < 0.9:
        return None
    db = 20 * np.log10(np.maximum(a, 1))
    med = np.median(db[ok])
    mad = 1.4826 * np.median(np.abs(db[ok] - med)) + 1e-6
    z = np.where(ok, (db - med) / mad, -np.inf)
    zs = z[HH - SH:HH + SH + 1, HW - SW:HW + SW + 1]
    kb = np.unravel_index(np.argmax(z), z.shape)
    ks = np.unravel_index(np.argmax(zs), zs.shape)
    return float(z[kb]), float(zs[ks]), (int(ks[0]) - SH, int(ks[1]) - SW)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("observation_id", type=int)
    ap.add_argument("ais_csv")
    ap.add_argument("--pol", default="VV")
    ap.add_argument("--sea-db", type=float, default=None)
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

    t_mid = scene_mid_time(scene_path)
    print("Scene mid time (UTC):", t_mid.isoformat())
    tracks = read_ais(args.ais_csv, t_mid)

    files = glob.glob(os.path.join(scene_path, "measurement", f"*-{args.pol.lower()}-*.tiff"))
    if not files:
        sys.exit(f"No {args.pol} measurement file in {scene_path}")

    rng = np.random.default_rng(0)

    with rasterio.open(files[0]) as src:
        H, W = src.height, src.width
        grid = sar.load_gcp_grid(src)
        lin = make_linear(grid)

        # ---------------- B. georeferencing ----------------
        sp_r, sp_c = pixel_spacing(grid)
        row_m, col_m = float(np.median(sp_r)), float(np.median(sp_c))
        print(f"\n[B] Pixel spacing from the GCP grid: azimuth {min(sp_r):.2f} to {max(sp_r):.2f} m, "
              f"range {min(sp_c):.2f} to {max(sp_c):.2f} m")

        pr, pc = rng.uniform(0, H - 1, 300), rng.uniform(0, W - 1, 300)
        lo, la = sar.pixel_to_lonlat(grid, pr, pc)
        r2, c2 = lin(lo, la)
        ok = np.isfinite(r2) & np.isfinite(c2)
        err = np.hypot((r2[ok] - pr[ok]) * row_m, (c2[ok] - pc[ok]) * col_m)
        print(f"[B] Round trip pixel -> lon/lat -> pixel: median {np.median(err):.1f} m, "
              f"max {err.max():.1f} m ({ok.sum()}/300 points inside the GCP hull)")

        # ---------------- AIS vessels ----------------
        vessels, no_fix = [], 0
        for mmsi, track in tracks.items():
            pos = vessel_at(track, t_mid)
            if pos is None:
                no_fix += 1
                continue
            vessels.append({"mmsi": mmsi, "lat": pos[0], "lon": pos[1],
                            "sog": pos[2], "length": pos[3]})
        if not vessels:
            sys.exit("No AIS vessel has fixes around the scene time.")

        lon = np.array([v["lon"] for v in vessels])
        lat = np.array([v["lat"] for v in vessels])
        r, c = lin(lon, lat)
        inside = np.isfinite(r) & np.isfinite(c) & (r >= 0) & (r < H) & (c >= 0) & (c < W)
        print(f"\nAIS tracks {len(tracks)}; no bracketing fix {no_fix}; "
              f"outside image {int((~inside).sum())}; in image {int(inside.sum())}"
              "   (earlier validation run: 342 / 51 / 15 / 276)")

        vessels = [v for v, k in zip(vessels, inside) if k]
        lon, lat, r, c = lon[inside], lat[inside], r[inside], c[inside]
        for v, rr_, cc_ in zip(vessels, r, c):
            v["row"], v["col"] = float(rr_), float(cc_)

        tps = make_tps(src)
        if tps is None:
            print("[B] rasterio GCPTransformer not available; thin-plate-spline check skipped")
        else:
            try:
                r_t, c_t = tps(lon, lat)
                d = np.hypot((r_t - r) * row_m, (c_t - c) * col_m)
                print(f"[B] Linear-triangle vs thin-plate-spline mapping of the AIS positions: "
                      f"median {np.median(d):.1f} m, 90th pct {np.percentile(d, 90):.1f} m, "
                      f"max {d.max():.1f} m")
            except Exception as exc:
                print("[B] thin-plate-spline check failed:", exc)

        # ---------------- A. sea-mask stages ----------------
        amp = sar.coarse_amplitude(src)
        valid = amp > 0
        dbc = 20 * np.log10(np.maximum(amp, 1))
        thr = args.sea_db if args.sea_db is not None else sar.otsu(dbc[valid])
        s0 = valid & (dbc < thr)
        s1 = ndi.binary_erosion(s0, iterations=sar.COAST_BUFFER)
        lab, n_lab = ndi.label(s1)
        s2 = s1.copy()
        if n_lab:
            sizes = ndi.sum(s1, lab, np.arange(1, n_lab + 1))
            s2 = np.concatenate(([False], sizes >= sar.MIN_WATER_CELLS))[lab]
        ref, _ = sar.sea_mask(src, args.sea_db)
        print(f"\n[A] Threshold {thr:.1f}; this replica is identical to sar.sea_mask: "
              f"{np.array_equal(s2, ref)}")

        edges = np.linspace(0, s0.shape[1], 11).astype(int)
        print("[A] Water share and median coarse level by range band (near to far in column order):")
        for a_, b_ in zip(edges[:-1], edges[1:]):
            v_ = valid[:, a_:b_]
            if v_.any():
                print(f"    columns {a_ * sar.F:>6}-{b_ * sar.F:<6} water {s0[:, a_:b_][v_].mean():.0%}, "
                      f"median {np.median(dbc[:, a_:b_][v_]):.1f} dB")

        vi = np.minimum((r // sar.F).astype(int), s0.shape[0] - 1)
        vj = np.minimum((c // sar.F).astype(int), s0.shape[1] - 1)
        f0, f1, f2 = s0[vi, vj], s1[vi, vj], s2[vi, vj]
        gap_db = dbc[vi, vj] - thr
        dist_m = ndi.distance_transform_edt(~s2)[vi, vj] * sar.F * (row_m + col_m) / 2
        lengths = np.array([v["length"] for v in vessels])
        long_ = np.isfinite(lengths) & (lengths >= MIN_LEN)

        print(f"\n[A] AIS vessels surviving each mask stage (all / length >= {MIN_LEN:g} m):")
        print(f"    in image:                         {len(vessels):>4} / {int(long_.sum())}")
        print(f"    water by threshold:               {int(f0.sum()):>4} / {int((f0 & long_).sum())}")
        print(f"    after erosion ({sar.COAST_BUFFER} cells):           {int(f1.sum()):>4} / {int((f1 & long_).sum())}")
        print(f"    after small-water filter (final): {int(f2.sum()):>4} / {int((f2 & long_).sum())}")
        rej = ~f0
        if rej.any():
            g = gap_db[rej]
            print(f"    rejected by the threshold: {int(rej.sum())}; their coarse level minus threshold: "
                  f"median {np.median(g):.1f} dB, {int((g < 3).sum())} within 3 dB of it")
        print(f"    lost at erosion: {int((f0 & ~f1).sum())}; lost at the small-water filter: "
              f"{int((f1 & ~f2).sum())}")
        if (~f2).any():
            print(f"    not searched: median distance to the nearest searched sea cell "
                  f"{np.median(dist_m[~f2]):.0f} m")

        # ---------------- C. visibility ----------------
        null_big, null_small = [], []
        cells = np.argwhere(s2)
        for idx in rng.permutation(len(cells)):
            if len(null_big) >= N_NULL:
                break
            i, j = cells[idx]
            rr_, cc_ = (i + rng.random()) * sar.F, (j + rng.random()) * sar.F
            if clean_fraction(s0, rr_, cc_) < CLEAN:
                continue
            p = peaks(src, rr_, cc_)
            if p is not None:
                null_big.append(p[0])
                null_small.append(p[1])

        tb = ts = None
        if len(null_big) >= 30:
            tb, ts = np.percentile(null_big, 99), np.percentile(null_small, 99)
            print(f"\n[C] Random open-sea windows (n={len(null_big)}): peak z median "
                  f"{np.median(null_big):.1f}, 99th percentile {tb:.1f}")
        else:
            print("\n[C] Too few clean sea windows for a null distribution; visibility not evaluated.")

        for k, v in enumerate(vessels):
            v.update(searched=bool(f2[k]), z_big=None, z_small=None, off_r=None, off_c=None)
            if tb is None or not (v["length"] == v["length"] and v["length"] >= MIN_LEN):
                continue
            if clean_fraction(s0, v["row"], v["col"]) < CLEAN:
                continue
            p = peaks(src, v["row"], v["col"])
            if p is not None:
                v["z_big"], v["z_small"] = p[0], p[1]
                v["off_r"], v["off_c"] = p[2][0] * row_m, p[2][1] * col_m

    if tb is not None:
        ev = [v for v in vessels if v["z_big"] is not None]
        vis = [v for v in ev if v["z_big"] >= tb]
        print(f"    evaluated (length >= {MIN_LEN:g} m, clean open-water window): {len(ev)}")
        print(f"    peak above the 99th percentile of random sea (visible): {len(vis)}")
        print(f"    of those, outside the detector's searched area: {sum(not v['searched'] for v in vis)}")

        print("\n    Largest evaluated vessels (z = peak in the +-1.1 km x +-0.3 km window):")
        for v in sorted(ev, key=lambda v: -v["length"])[:25]:
            print(f"    mmsi {v['mmsi']:>10} len {v['length']:>5.0f} m sog {v['sog']:>5.1f} kn "
                  f"searched={str(v['searched']):<5} z={v['z_big']:>5.1f} "
                  f"{'VISIBLE' if v['z_big'] >= tb else 'not visible'}")

        stat = [v for v in ev if v["sog"] == v["sog"] and v["sog"] < 0.5 and v["z_small"] >= ts]
        if stat:
            print(f"\n    Stationary vessels with a clear peak within +-300 m (n={len(stat)}):")
            for v in stat:
                print(f"    mmsi {v['mmsi']:>10} peak offset azimuth {v['off_r']:>6.0f} m, "
                      f"range {v['off_c']:>6.0f} m")
            print(f"    median offset: azimuth {np.median([v['off_r'] for v in stat]):.0f} m, "
                  f"range {np.median([v['off_c'] for v in stat]):.0f} m")

    out = f"/app/data/diagnose_{obs_id}_vessels.csv"
    with open(out, "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["mmsi", "lat", "lon", "length_m", "sog_kn", "row", "col",
                     "threshold_water", "after_erosion", "searched",
                     "z_big", "z_small", "off_azimuth_m", "off_range_m"])
        for k, v in enumerate(vessels):
            wr.writerow([v["mmsi"], f"{v['lat']:.5f}", f"{v['lon']:.5f}", v["length"], v["sog"],
                         f"{v['row']:.1f}", f"{v['col']:.1f}", bool(f0[k]), bool(f1[k]),
                         v["searched"], v["z_big"], v["z_small"], v["off_r"], v["off_c"]])
    print("\nWrote:", out)


if __name__ == "__main__":
    main()