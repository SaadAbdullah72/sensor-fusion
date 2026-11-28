"""One command for the whole SAR ship pipeline.

For every Sentinel-1 observation (or the ids given):
  1. fetch the NOAA AIS reports for the scene (when a daily file exists),
  2. detect ships with the land-polygon sea mask (k=7, min-z=8.5, 2000 m from land),
  3. attach evidence (AIS / Global Fishing Watch / repeat detections) and store the results,
then refresh the cross-scene repeat test and print a summary.

Run inside the backend container:
    python scripts/run_sar_pipeline.py [--ids 84 85] [--gfw FILE] [--no-ais]
        [--land-file /app/data/ref/ne_10m_land.geojson] [--land-buffer-m 2000]
        [--k 7] [--min-z 8.5]
"""
import argparse
import glob
import os
import re
import subprocess
import sys

import sqlalchemy as sa

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from app.database import SessionLocal

DATA = "/app/data"
REF = f"{DATA}/ref"
MODEL = "zscore-s1"
REPEAT_RADIUS_M = 150.0
STATUSES = ("ais_confirmed", "ais_gfw_conflict", "gfw_corroborated",
            "fixed_object_candidate", "unverified")
KEEP = ("Land polygon", "Detections:", "AIS vessels in the image", " m: ", "AIS-matched",
        "GFW detections for this scene", "No GFW rows", "ais_", "gfw_", "fixed_object",
        "unverified", "Stored", "Error", "Traceback", "WARNING", "No searchable")
RECALL = re.compile(r"^\s*(< 20 m|20-50 m|50-100 m|>= 100 m):\s*(\d+)/(\d+)\s*$")


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)


def gfw_files():
    found = {}
    for p in glob.glob(f"{REF}/sar_vessel_detections*.csv") + glob.glob(f"{REF}/sar_vessel_detections*.tsv"):
        m = re.search(r"(\d{6})", os.path.basename(p))
        if m:
            found[m.group(1)] = p
    return found


def ensure_ais(obs_id):
    path = f"{DATA}/ais_scene_{obs_id}.csv"
    if os.path.isfile(path) and os.path.getsize(path) > 200:
        return path, "cached"
    res = run([sys.executable, os.path.join(HERE, "extract_ais_scene.py"), str(obs_id)])
    if res.returncode != 0 or not os.path.isfile(path):
        if os.path.isfile(path):
            os.remove(path)
        tail = (res.stderr or res.stdout).strip().splitlines()[-1:]
        return None, "unavailable (" + (tail[0][:90] if tail else "download failed") + ")"
    return path, "downloaded"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", type=int, nargs="+", default=None)
    ap.add_argument("--land-file", default=f"{REF}/ne_10m_land.geojson")
    ap.add_argument("--land-buffer-m", type=float, default=2000.0)
    ap.add_argument("--k", type=float, default=7.0)
    ap.add_argument("--min-z", type=float, default=8.5)
    ap.add_argument("--gfw", default=None, help="use this GFW file for every scene")
    ap.add_argument("--no-ais", action="store_true")
    args = ap.parse_args()

    if not os.path.isfile(args.land_file):
        sys.exit(f"Land polygon file not found: {args.land_file}")

    db = SessionLocal()
    try:
        scenes = db.execute(sa.text(
            "SELECT observation_id, acquired_at, file_path FROM observations "
            "WHERE sensor_id = 2 ORDER BY acquired_at DESC"
        )).all()
    finally:
        db.close()

    if args.ids:
        scenes = [s for s in scenes if s[0] in args.ids]

    by_month = gfw_files()
    scenes.sort(key=lambda s: (f"{s[1]:%Y%m}" not in by_month, -s[1].timestamp()))
    print(f"{len(scenes)} Sentinel-1 scene(s); GFW files by month: "
          f"{ {k: os.path.basename(v) for k, v in by_month.items()} or 'none' }")

    info = {}
    for obs_id, acquired_at, file_path in scenes:
        name = os.path.basename(file_path.rstrip("/"))
        print(f"\n=== Scene {obs_id}: {acquired_at:%Y-%m-%d %H:%M} UTC  {name}")

        if not glob.glob(os.path.join(file_path, "measurement", "*.tiff")):
            print("  skipped: no measurement file on disk")
            continue

        ais, note = (None, "skipped") if args.no_ais else ensure_ais(obs_id)
        print("  AIS:", note)

        gfw = args.gfw or by_month.get(f"{acquired_at:%Y%m}")
        print("  GFW file:", os.path.basename(gfw) if gfw else "none for this month")

        cmd = [sys.executable, os.path.join(HERE, "verify_detections.py"), str(obs_id),
               "--land-file", args.land_file, "--land-buffer-m", str(args.land_buffer_m),
               "--k", str(args.k), "--min-z", str(args.min_z)]
        if ais:
            cmd += ["--ais", ais]
        if gfw:
            cmd += ["--gfw", gfw]

        res = run(cmd)
        out = (res.stdout or "") + (res.stderr or "")
        with open(f"{DATA}/sar_pipeline_{obs_id}.log", "w", encoding="utf-8") as f:
            f.write(out)

        for line in out.splitlines():
            if any(key in line for key in KEEP):
                print("  " + line.strip())
        if res.returncode != 0:
            print("  FAILED. Last lines of the log:")
            for line in out.strip().splitlines()[-8:]:
                print("   ", line)
            continue

        info[obs_id] = {m.group(1): f"{m.group(2)}/{m.group(3)}"
                        for m in (RECALL.match(l) for l in out.splitlines()) if m}

    # Cross-scene repeat test, recomputed once every scene has its detections.
    db = SessionLocal()
    try:
        db.execute(
            sa.text(
                """
                UPDATE detection_evidence e
                SET repeats_in_scenes = r.n,
                    status = CASE
                        WHEN e.status IN ('unverified', 'fixed_object_candidate')
                            THEN CASE WHEN r.n > 0 THEN 'fixed_object_candidate' ELSE 'unverified' END
                        ELSE e.status
                    END,
                    updated_at = now()
                FROM (
                    SELECT d.id AS id,
                           (SELECT count(DISTINCT d2.observation_id)
                              FROM detections d2
                             WHERE d2.class_name = 'ship'
                               AND d2.model = :m
                               AND d2.observation_id <> d.observation_id
                               AND ST_DWithin(CAST(d.location AS geography),
                                              CAST(d2.location AS geography), :r)) AS n
                      FROM detections d
                     WHERE d.class_name = 'ship' AND d.model = :m
                ) r
                WHERE e.detection_id = r.id
                """
            ),
            {"m": MODEL, "r": REPEAT_RADIUS_M},
        )
        db.commit()

        counts = {}
        for obs_id, status, n in db.execute(
            sa.text(
                """
                SELECT d.observation_id, e.status, count(*)
                FROM detections d JOIN detection_evidence e ON e.detection_id = d.id
                WHERE d.class_name = 'ship' AND d.model = :m
                GROUP BY d.observation_id, e.status
                """
            ),
            {"m": MODEL},
        ):
            counts.setdefault(obs_id, {})[status] = n
    finally:
        db.close()

    print("\n" + "=" * 100)
    print("SUMMARY (after the cross-scene repeat test)")
    print(f"{'scene':>5} {'date':<11}{'ships':>6}{'AIS':>5}{'confl':>6}{'GFW':>5}{'fixed?':>7}{'unver':>6}"
          "   AIS recall in searched water: >=100 m | 50-100 m | 20-50 m | <20 m")
    for obs_id, acquired_at, _ in scenes:
        c = counts.get(obs_id, {})
        r = info.get(obs_id, {})
        print(f"{obs_id:>5} {acquired_at:%Y-%m-%d} {sum(c.values()):>6}"
              f"{c.get('ais_confirmed', 0):>5}{c.get('ais_gfw_conflict', 0):>6}"
              f"{c.get('gfw_corroborated', 0):>5}{c.get('fixed_object_candidate', 0):>7}"
              f"{c.get('unverified', 0):>6}   "
              f"{r.get('>= 100 m', '-'):>6} | {r.get('50-100 m', '-'):>6} | "
              f"{r.get('20-50 m', '-'):>6} | {r.get('< 20 m', '-'):>6}")
    print("Full logs: /app/data/sar_pipeline_<id>.log")


if __name__ == "__main__":
    main()