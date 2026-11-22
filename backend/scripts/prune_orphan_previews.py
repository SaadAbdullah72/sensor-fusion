"""Deletes preview PNGs whose observation no longer exists.

Dry run by default:  python scripts/prune_orphan_previews.py
Delete:              python scripts/prune_orphan_previews.py --apply
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import SessionLocal
from app.models.observation import Observation
from app.services.preview import PREVIEW_DIR

NAME = re.compile(r"^(?:ndvi_)?(\d+)\.png$")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        ids = {i for (i,) in db.query(Observation.observation_id)}
    finally:
        db.close()

    orphans = 0
    for name in sorted(os.listdir(PREVIEW_DIR)):
        match = NAME.match(name)
        if not match or int(match.group(1)) in ids:
            continue
        orphans += 1
        print(("deleting " if args.apply else "orphan   ") + name)
        if args.apply:
            os.remove(os.path.join(PREVIEW_DIR, name))

    print(f"{orphans} orphan file(s)" + ("" if args.apply else " (dry run, use --apply)"))


if __name__ == "__main__":
    main()