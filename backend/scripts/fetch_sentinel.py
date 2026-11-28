"""Downloads a Sentinel scene over a point and hands it to auto-ingest.

Usage:
  python scripts/fetch_sentinel.py s2|s1 <lat> <lon> [days_back=60]
  python scripts/fetch_sentinel.py s1 <lat> <lon> --start 2025-06-01 --end 2025-06-30 --list
  python scripts/fetch_sentinel.py s1 <lat> <lon> --start 2025-06-14 --end 2025-06-15 --pick 0

--end is exclusive. --list prints the matching scenes (newest first) and downloads nothing.
"""
import argparse
import os
import shutil
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.fetchers import sentinel1, sentinel2
from app.fetchers.copernicus import download_product_s3
from app.ingestion.sentinel2 import BAND_SPECS

DATA_ROOT = "/app/data"
STAGING = os.path.join(DATA_ROOT, "_incoming")  # not watched by auto-ingest

# Only the files the ingestors actually read.
S2_INCLUDE = r"MTD_MSIL2A\.xml$|" + "|".join(
    rf"IMG_DATA/R{s['resolution']}/.*_{band}_{s['resolution']}\.jp2$"
    for band, s in BAND_SPECS.items()
)
S1_INCLUDE = r"manifest\.safe$|/measurement/.*\.tiff$"

ap = argparse.ArgumentParser(
    description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
)
ap.add_argument("mission", choices=["s1", "s2"])
ap.add_argument("lat", type=float)
ap.add_argument("lon", type=float)
ap.add_argument("days_back", type=int, nargs="?", default=60)
ap.add_argument("--start", help="YYYY-MM-DD (inclusive)")
ap.add_argument("--end", help="YYYY-MM-DD (exclusive)")
ap.add_argument("--list", action="store_true", help="list scenes, do not download")
ap.add_argument("--pick", type=int, default=0, help="index in the list to download")
args = ap.parse_args()

lat, lon = args.lat, args.lon
bbox = f"{lon - 0.01},{lat - 0.01},{lon + 0.01},{lat + 0.01}"
start = args.start or (date.today() - timedelta(days=args.days_back)).isoformat()
end = args.end or (date.today() + timedelta(days=1)).isoformat()
top = 20

if args.mission == "s2":
    products = sentinel2.search_products(bbox, start, end, max_cloud_cover=20, top=top)
    folder, include = "sentinel2", S2_INCLUDE
else:
    products = sentinel1.search_products(bbox, start, end, top=top)
    folder, include = "sentinel1", S1_INCLUDE

if not products:
    sys.exit(f"No {args.mission} products between {start} and {end}.")

if args.list:
    for i, p in enumerate(products):
        print(i, p["Name"], (p.get("ContentDate") or {}).get("Start"))
    sys.exit(0)

if args.pick >= len(products):
    sys.exit(f"--pick {args.pick} is out of range (0 to {len(products) - 1}).")

product = products[args.pick]
print("Scene:", product["Name"])

final = os.path.join(DATA_ROOT, folder, product["Name"])
if os.path.exists(final):
    sys.exit(f"Already present: {final}")

os.makedirs(STAGING, exist_ok=True)
local = download_product_s3(product["S3Path"], STAGING, include=include)

os.makedirs(os.path.dirname(final), exist_ok=True)
shutil.move(local, final)  # appears in the watched folder only when complete
print("Ready for auto-ingest:", final)