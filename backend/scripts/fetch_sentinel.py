"""Downloads the newest Sentinel scene over a point and hands it to auto-ingest.

Usage: python scripts/fetch_sentinel.py s2|s1 <lat> <lon> [days_back=60]
"""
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

if len(sys.argv) < 4 or sys.argv[1] not in ("s1", "s2"):
    sys.exit(__doc__)

mission = sys.argv[1]
lat, lon = float(sys.argv[2]), float(sys.argv[3])
days = int(sys.argv[4]) if len(sys.argv) > 4 else 60

bbox = f"{lon - 0.01},{lat - 0.01},{lon + 0.01},{lat + 0.01}"
start = (date.today() - timedelta(days=days)).isoformat()
end = (date.today() + timedelta(days=1)).isoformat()

if mission == "s2":
    products = sentinel2.search_products(bbox, start, end, max_cloud_cover=20, top=5)
    folder, include = "sentinel2", S2_INCLUDE
else:
    products = sentinel1.search_products(bbox, start, end, top=5)
    folder, include = "sentinel1", S1_INCLUDE

if not products:
    sys.exit(f"No {mission} products in the last {days} days. Try a larger days_back.")

product = products[0]  # newest first
print("Scene:", product["Name"])

final = os.path.join(DATA_ROOT, folder, product["Name"])
if os.path.exists(final):
    sys.exit(f"Already present: {final}")

os.makedirs(STAGING, exist_ok=True)
local = download_product_s3(product["S3Path"], STAGING, include=include)

os.makedirs(os.path.dirname(final), exist_ok=True)
shutil.move(local, final)  # appears in the watched folder only when complete
print("Ready for auto-ingest:", final)