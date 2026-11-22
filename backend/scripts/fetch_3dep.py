
"""Downloads the USGS 3DEP LiDAR tile covering a point and ingests it.

Usage: python scripts/fetch_3dep.py <lat> <lon> [acquired YYYY-MM-DD]

Without a date, acquisition is approximated as Jan 1 of the survey year
found in the tile title (e.g. LID2025).
"""
import json
import os
import re
import sys
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import SessionLocal
from app.fetchers.usgs3dep import download_file
from app.ingestion.usgs3dep import USGS3DEPIngestor

API = "https://tnmaccess.nationalmap.gov/api/v1/products"
PAD = 0.002

lat, lon = float(sys.argv[1]), float(sys.argv[2])

query = urlencode(
    {
        "datasets": "Lidar Point Cloud (LPC)",
        "bbox": f"{lon - PAD},{lat - PAD},{lon + PAD},{lat + PAD}",
        "max": 20,
        "outputFormat": "JSON",
    }
)
request = Request(f"{API}?{query}")
with urlopen(request, timeout=60) as resp:
    items = json.load(resp).get("items", [])


def contains_point(item):
    box = item.get("boundingBox") or {}
    try:
        return box["minX"] <= lon <= box["maxX"] and box["minY"] <= lat <= box["maxY"]
    except KeyError:
        return True  # no bbox info: keep the candidate


candidates = [i for i in items if i.get("downloadURL") and contains_point(i)]
if not candidates:
    sys.exit("No LiDAR tile found at this point.")


def survey_year(i):
    m = re.search(r"(?:LID|_)((?:19|20)\d{2})", i["title"])
    return int(m.group(1)) if m else 0


# Newest survey first; the smallest tile within it keeps the download short.
newest = max(survey_year(i) for i in candidates)
item = min(
    (i for i in candidates if survey_year(i) == newest),
    key=lambda i: i.get("sizeInBytes") or 0,
)
print(f"Tile: {item['title'].strip()} ({(item.get('sizeInBytes') or 0) / 1e6:.0f} MB)")

if len(sys.argv) > 3:
    acquired = datetime.strptime(sys.argv[3], "%Y-%m-%d")
else:
    year = survey_year(item) or int(item["publicationDate"][:4])
    acquired = datetime(year, 1, 1)
acquired = acquired.replace(tzinfo=timezone.utc)

dest_dir = "/app/data/usgs3dep"
dest = os.path.join(dest_dir, item["downloadURL"].split("/")[-1])
expected = item.get("sizeInBytes") or 0
print("URL:", item["downloadURL"])

if os.path.exists(dest) and expected and os.path.getsize(dest) >= 0.99 * expected:
    path = dest
    print("Already downloaded:", path)
else:
    path = download_file(item["downloadURL"], dest_dir)
    print("Downloaded:", path)

db = SessionLocal()
try:
    obs_id = USGS3DEPIngestor(
        sensor_id=3, laz_file_path=path, acquired_at=acquired
    ).run(path, db)
    print("Ingested observation", obs_id)
except Exception:
    db.rollback()
    raise
finally:
    db.close()
