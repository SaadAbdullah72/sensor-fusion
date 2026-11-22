"""Downloads one NEXRAD scan; auto-ingest picks it up within 30 seconds.

Usage: python scripts/fetch_nexrad.py KTBW 2026/11/09
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.fetchers.nexrad import download_scan, list_scans

station, date = sys.argv[1], sys.argv[2]

keys = list_scans(station, date)
print(f"{len(keys)} scans for {station} on {date}")

if not keys:
    sys.exit("No scans found. Try an earlier date (YYYY/MM/DD).")

# Middle of the day, to avoid partial scans at the day boundaries.
print("downloaded:", download_scan(keys[len(keys) // 2], "/app/data/nexrad"))