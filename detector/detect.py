"""Runs object detection on a UAV flight and stores each object's ground position.

Usage: python detect.py <observation_id> [--conf 0.3] [--limit N] [--size m]

People and vehicles come from an aerial-trained (VisDrone) model run over
overlapping full-resolution tiles. Boats and umbrellas, which VisDrone lacks,
come from the COCO model.
"""
import argparse
import json
import math
import os
import sys
from collections import Counter

import numpy as np
import psycopg
import torch
from huggingface_hub import hf_hub_download
from PIL import Image, ImageDraw
from pyproj import Geod
from torchvision.ops import batched_nms
from ultralytics import YOLO
from relabel import Relabeler, context_crop, crop_window

GEOD = Geod(ellps="WGS84")
WEIGHTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "weights")
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")
IGNORED_CLASSES = {"bicycle", "motorcycle"}  # on this beach: bags, wheels, gear

COARSE = {
    "car": "vehicle",
    "truck": "vehicle",
    "trailer": "vehicle",
    "cart": "vehicle",
    "boat": "vehicle",
    "watercraft": "vehicle",
}
# VisDrone class -> name stored in the database. Tricycles are dropped.
VISDRONE_CLASSES = {
    "pedestrian": "person",
    "people": "person",
    "car": "car",
    "van": "car",
    "truck": "truck",
    "bus": "bus",

}

# COCO model, only for classes VisDrone doesn't have.
COCO_WEIGHTS = "yolov8s.pt"
COCO_CLASSES = {"boat": "boat", "umbrella": "umbrella"}
COCO_MIN_CONF = 0.5

TILE_PX = 1280
TILE_OVERLAP = 0.2
FULL_IMGSZ = 1536
MAX_RANGE_M = 120.0         # ignore objects farther than this from the camera
MIN_DEPRESSION_DEG = 15.0   # ignore rays near the horizon (huge ground error)
DEDUP_RADIUS_M = 3.0        # same class within this distance = same object
CLASS_RADIUS_M = {"umbrella": 8.0}  # elevated, sparse objects: positions scatter more
DEFAULT_F35 = 24.0          # fallback 35mm-equivalent focal length (typical DJI)

# Plausible real-world widths (metres). Anything outside is a false positive.
WIDTH_RANGE_M = {
    "person": (0.35, 2.5),
    "bicycle": (0.4, 2.5),
    "motorcycle": (0.4, 3.0),
    "car": (1.2, 6.5),
    "truck": (1.8, 14.0),
    "bus": (2.0, 16.0),
    "umbrella": (0.6, 3.5),
    "boat": (0.8, 30.0),
}


def load_visdrone(size: str) -> YOLO:
    path = hf_hub_download(
        repo_id=f"mshamrai/yolov8{size}-visdrone",
        filename="best.pt",
        local_dir=os.path.join(WEIGHTS_DIR, f"visdrone-{size}"),
    )
    return YOLO(path)


def focal_px(path: str, w: int, h: int) -> float:
    """Focal length in pixels, from the 35mm-equivalent focal length in EXIF."""
    with Image.open(path) as im:
        f35 = im.getexif().get_ifd(0x8769).get(0xA405)  # FocalLengthIn35mmFilm
    f35 = float(f35) if f35 else DEFAULT_F35
    return f35 * math.hypot(w, h) / 43.27  # 43.27 mm = 35mm-film diagonal


def pixel_to_ground(u, v, w, h, f, lat, lon, height, yaw_deg, pitch_deg):
    """Projects an image pixel onto flat ground. Returns (lat, lon) or None.

    yaw: degrees clockwise from north; pitch: -90 = straight down.
    Camera roll is ignored (small for a gimbal-stabilised camera).
    """
    psi, theta = math.radians(yaw_deg), math.radians(pitch_deg)

    fwd = np.array(
        [math.sin(psi) * math.cos(theta), math.cos(psi) * math.cos(theta), math.sin(theta)]
    )  # east, north, up
    right = np.array([math.cos(psi), -math.sin(psi), 0.0])
    up = np.cross(right, fwd)

    ray = fwd + ((u - w / 2) / f) * right - ((v - h / 2) / f) * up

    if ray[2] >= 0:
        return None  # points at or above the horizon

    depression = math.degrees(math.asin(-ray[2] / np.linalg.norm(ray)))
    if depression < MIN_DEPRESSION_DEG:
        return None

    t = height / -ray[2]
    east, north = t * ray[0], t * ray[1]
    distance = math.hypot(east, north)
    if distance > MAX_RANGE_M:
        return None

    azimuth = math.degrees(math.atan2(east, north))
    lon2, lat2, _ = GEOD.fwd(lon, lat, azimuth, distance)
    return lat2, lon2


def origins(length: int, tile: int) -> list[int]:
    """Window start positions along one axis (a single window if tile >= length)."""
    if tile >= length:
        return [0]

    stride = int(tile * (1 - TILE_OVERLAP))
    starts = list(range(0, length - tile, stride))
    starts.append(length - tile)
    return starts


def run_model(model, image, class_map, conf, tile):
    """Runs `model` over tile x tile windows (tile >= image size = whole image).

    Returns [{"cls", "conf", "box"}] in full-image pixels, merged across windows.
    """
    w, h = image.size
    wanted = [i for i, name in model.names.items() if name in class_map]
    imgsz = min(tile, FULL_IMGSZ)

    boxes, scores, labels = [], [], []

    for y0 in origins(h, tile):
        for x0 in origins(w, tile):
            window = image.crop((x0, y0, min(x0 + tile, w), min(y0 + tile, h)))
            tw, th = window.size

            result = model.predict(
                window, imgsz=imgsz, conf=conf, classes=wanted, verbose=False
            )[0]

            for box in result.boxes:
                x1, y1, x2, y2 = box.xyxy[0].tolist()

                # A box cut by an interior window edge is seen whole by its neighbour.
                if (
                    (x1 < 3 and x0 > 0)
                    or (y1 < 3 and y0 > 0)
                    or (x2 > tw - 3 and x0 + tw < w)
                    or (y2 > th - 3 and y0 + th < h)
                ):
                    continue

                boxes.append([x1 + x0, y1 + y0, x2 + x0, y2 + y0])
                scores.append(float(box.conf))
                labels.append(class_map[model.names[int(box.cls)]])

    if not boxes:
        return []

    names = sorted(set(labels))
    keep = batched_nms(
        torch.tensor(boxes, dtype=torch.float32),
        torch.tensor(scores, dtype=torch.float32),
        torch.tensor([names.index(label) for label in labels]),
        iou_threshold=0.5,
    ).tolist()

    return [{"cls": labels[i], "conf": scores[i], "box": boxes[i]} for i in keep]


def width_ok(d: dict, person_min: float) -> bool:
    """Is the box's real-world width plausible for its class? (No width = keep.)"""
    w = d.get("width_m")
    if w is None:
        return True

    lo, hi = WIDTH_RANGE_M[d["cls"]]
    if d["cls"] == "person":
        lo = person_min

    return lo <= w <= hi


def save_sheet(items, paths, out_path, cell=160, cols=8, limit=64):
    """Contact sheet of detections (highest confidence first), labelled conf + width."""
    items = sorted(items, key=lambda d: -d["conf"])[:limit]
    if not items:
        return None

    sheet = Image.new(
        "RGB", (cols * cell, math.ceil(len(items) / cols) * cell), (27, 33, 43)
    )
    draw = ImageDraw.Draw(sheet)

    for i, d in enumerate(items):
        left, top, right, _ = crop_window(d["bbox"])
        crop = context_crop(paths[d["img_id"]], d["bbox"])
        k = cell / (right - left)
        x1, y1, x2, y2 = d["bbox"]

        crop = crop.resize((cell, cell))
        ImageDraw.Draw(crop).rectangle(
            ((x1 - left) * k, (y1 - top) * k, (x2 - left) * k, (y2 - top) * k),
            outline=(255, 235, 59),
            width=1,
        )

        x, y = (i % cols) * cell, (i // cols) * cell
        sheet.paste(crop, (x, y))
        width = d.get("width_m")
        label = f"{d['conf']:.2f}" + (f"  {width:.2f}m" if width is not None else "")
        draw.rectangle((x, y, x + 92, y + 12), fill=(0, 0, 0))
        draw.text((x + 2, y + 1), label, fill=(255, 255, 255))

    sheet.save(out_path)
    return out_path


def radius_histogram(detections, max_m: int = 20):
    """Nearest same-class distance to a detection in ANOTHER photo (non-persons).

    Duplicates of one object form a hump near 0; distinct neighbours form a second
    hump further out. Choose the merge radius at the dip between them.
    """
    by_class: dict[str, list] = {}
    for d in detections:
        if d["cls"] != "person":
            by_class.setdefault(d["cls"], []).append(d)

    bins = [0] * max_m
    for items in by_class.values():
        for a in items:
            nearest = min(
                (
                    GEOD.inv(a["lon"], a["lat"], b["lon"], b["lat"])[2]
                    for b in items
                    if b["img_id"] != a["img_id"]
                ),
                default=None,
            )
            if nearest is not None and nearest < max_m:
                bins[int(nearest)] += 1

    for i, n in enumerate(bins):
        print(f"{i:2d}-{i + 1:<2d} m | {'#' * n} {n}")


def dedupe(detections: list[dict], static_radius: float) -> list[dict]:
    """Merges detections of the same object seen in different photos.

    - Same class, within the merge radius (people move, so they keep a small one).
    - Never two detections from the same photo: one photo can't show an object twice.
    - The merged position is the confidence-weighted mean, which cancels pose error;
      the crop shown for it comes from the most confident detection.
    """
    groups: list[dict] = []

    for d in sorted(detections, key=lambda d: -d["conf"]):
        radius = CLASS_RADIUS_M.get(
        d["cls"], DEDUP_RADIUS_M if d["cls"] == "person" else static_radius
    )

        for g in groups:
            best = g["members"][0]
            if best["cls"] != d["cls"] or d["img_id"] in g["images"]:
                continue

            _, _, dist = GEOD.inv(best["lon"], best["lat"], d["lon"], d["lat"])
            if dist < radius:
                g["members"].append(d)
                g["images"].add(d["img_id"])
                break
        else:
            groups.append({"members": [d], "images": {d["img_id"]}})

    kept = []
    for g in groups:
        members = g["members"]
        total = sum(m["conf"] for m in members)

        merged = dict(members[0])
        merged["lat"] = sum(m["lat"] * m["conf"] for m in members) / total
        merged["lon"] = sum(m["lon"] * m["conf"] for m in members) / total
        kept.append(merged)

    return kept


def detect_flight(images, folder, args):
    """The slow part: tiled detection on every photo, projected onto the ground."""
    visdrone = load_visdrone(args.size)
    coco = YOLO(COCO_WEIGHTS)

    raw: list[dict] = []

    for n, (img_id, fname, lat, lon, alt, yaw, pitch) in enumerate(images, 1):
        path = os.path.join(folder, fname)
        if not os.path.isfile(path):
            print("missing:", path)
            continue

        lat, lon, alt, yaw, pitch = map(float, (lat, lon, alt, yaw, pitch))

        image = Image.open(path).convert("RGB")
        w, h = image.size
        f = focal_px(path, w, h)

        found = run_model(visdrone, image, VISDRONE_CLASSES, args.conf, TILE_PX)
        found += run_model(coco, image, COCO_CLASSES, COCO_MIN_CONF, max(w, h))

        for d in found:
            x1, y1, x2, y2 = d["box"]
            u = (x1 + x2) / 2
            # Oblique view: the box bottom touches the ground. Straight down: use the centre.
            v = y2 if pitch > -75 else (y1 + y2) / 2

            ground = pixel_to_ground(u, v, w, h, f, lat, lon, alt, yaw, pitch)
            if ground is None:
                continue

            
            # Real-world box width, stored so the size filter can be tuned later.
            left = pixel_to_ground(x1, v, w, h, f, lat, lon, alt, yaw, pitch)
            right = pixel_to_ground(x2, v, w, h, f, lat, lon, alt, yaw, pitch)
            width_m = None
            if left and right:
                _, _, width_m = GEOD.inv(left[1], left[0], right[1], right[0])
                width_m = float(width_m)


            raw.append(
    {
        "img_id": img_id,
        "cls": d["cls"],
        "conf": d["conf"],
        "lat": ground[0],
        "lon": ground[1],
        "bbox": [int(x1), int(y1), int(x2), int(y2)],
        "width_m": width_m,
    }
)

        if n % 5 == 0 or n == len(images):
            print(f"{n}/{len(images)} images, {len(raw)} raw detections")

    return raw

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("observation_id", type=int)
    parser.add_argument("--conf", type=float, default=0.3)
    parser.add_argument("--limit", type=int, default=0, help="first N images only")
    parser.add_argument("--size", choices=["s", "m", "l"], default="m")
    parser.add_argument(
    "--fine", action="store_true",
    help="keep the fine vehicle classes instead of merging them",
)
    parser.add_argument(
        "--reuse", action="store_true",
        help="skip the slow detection and reuse the cached raw detections",
    )
    parser.add_argument(
        "--static-radius", type=float, default=3.5,
        help="merge radius in metres for non-person classes",
    )
    parser.add_argument(
        "--person-min-width", type=float, default=0.35,
        help="persons with a narrower real-world box are discarded",
    )
    parser.add_argument(
        "--radius-stats", action="store_true",
        help="print the duplicate-distance histogram and exit (database untouched)",
    )
    args = parser.parse_args()

    os.makedirs(CACHE_DIR, exist_ok=True)
    cache_path = os.path.join(CACHE_DIR, f"raw_{args.observation_id}.json")

    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        row = conn.execute(
            "SELECT file_path FROM observations "
            "WHERE observation_id = %s AND sensor_id = 5",
            (args.observation_id,),
        ).fetchone()
        if not row:
            sys.exit(f"Observation {args.observation_id} is not a UAV observation.")

        folder = row[0].split("#")[0]

        images = conn.execute(
            """
            SELECT id, filename, ST_Y(location), ST_X(location),
                   altitude_m, kappa_deg, phi1_deg
            FROM uav_images
            WHERE observation_id = %s AND altitude_m > 0
              AND kappa_deg IS NOT NULL AND phi1_deg IS NOT NULL
            ORDER BY filename
            """,
            (args.observation_id,),
        ).fetchall()

        if args.limit:
            images = images[: args.limit]
        if not images:
            sys.exit("No images with pose data for this observation.")

        if args.reuse:
            if not os.path.isfile(cache_path):
                sys.exit("No cached detections yet: run once without --reuse.")
            with open(cache_path) as f:
                raw = json.load(f)
            if raw and "width_m" not in raw[0]:
                sys.exit("Cache is from an older version: run once without --reuse.")
            print(f"Loaded {len(raw)} cached raw detections")
        else:
            raw = detect_flight(images, folder, args)
            if not args.limit:  # never cache a partial run
                with open(cache_path, "w") as f:
                    json.dump(raw, f)

        paths = {img_id: os.path.join(folder, fname) for img_id, fname, *_ in images}

        # Fast stages: size filter, CLIP relabelling, merging.
        raw = [d for d in raw if d["cls"] not in IGNORED_CLASSES]
        in_range = [d for d in raw if width_ok(d, args.person_min_width)]
        out_range = [d for d in raw if not width_ok(d, args.person_min_width)]
        dropped = Counter(d["cls"] for d in out_range)

        
        person_drops = [d for d in out_range if d["cls"] == "person"]

        if person_drops:
            try:
                sheet_path = os.path.join(CACHE_DIR, "dropped_person.png")
                sheet = save_sheet(person_drops, paths, sheet_path)

                if sheet:
                    print(f"Dropped-person sheet saved: {sheet}")

            except OSError as e:
                print(f"WARNING: Could not save dropped-person sheet: {e}")


        
        labelled, flows = Relabeler().apply(in_range, paths)
        relabelled = sum(n for (_, out), n in flows.items() if out.startswith("->"))
        rejected = sum(n for (_, out), n in flows.items() if out == "rejected")

        for (before, outcome), n in sorted(flows.items()):
            print(f"  CLIP: {before} {outcome}: {n}")

        if not args.fine:
            for d in labelled:
                d["cls"] = COARSE.get(d["cls"], d["cls"])
        if args.radius_stats:
            radius_histogram(labelled)
            return

        kept = dedupe(labelled, args.static_radius)

        conn.execute(
            "DELETE FROM detections WHERE observation_id = %s", (args.observation_id,)
        )
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO detections
                    (observation_id, uav_image_id, class_name, confidence,
                     location, bbox_px, model)
                VALUES (%s, %s, %s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326),
                        %s::int[], %s)
                """,
                [
                    (
                        args.observation_id, d["img_id"], d["cls"], d["conf"],
                        d["lon"], d["lat"], d["bbox"],
                        f"visdrone-{args.size}+coco-s+clip",
                    )
                    for d in kept
                ],
            )

    print(
        f"Stored {len(kept)} unique detections from {len(raw)} raw "
        f"({sum(dropped.values())} dropped by size check). "
        f"CLIP relabelled {relabelled} and rejected {rejected}."
    )
    for cls, n in sorted(dropped.items()):
        print(f"  size check dropped {cls}: {n}")
    for name, count in Counter(d["cls"] for d in kept).most_common():
        print(f"  {name}: {count}")


if __name__ == "__main__":
    main()
