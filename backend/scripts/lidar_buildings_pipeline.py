"""LiDAR building footprint detection with an independent evaluation.

Two methods are stored and evaluated on every LiDAR tile:
  lidar-ndsm   our detector: height above ground (nDSM), return structure, roughness
  las-class6   the provider's building classification (LAS class 6), same post-processing

References (independent of our code; neither is perfect):
  OpenStreetMap (ways and multipolygon relations, via Overpass, split into sub-boxes with retries)
  Overture Maps buildings (downloaded from Overture's S3 bucket with the overturemaps tool)
The two are merged into one reference (duplicates dropped); each is also evaluated alone.
If no reference can be downloaded, the tile is skipped and stored results stay unchanged.

Also written: a miss analysis, a registration-offset diagnostic, relaxed (+-2 m) metrics, and an
image chip (hillshade + height) for every stored footprint. Parameters are fixed a priori.

Run inside the backend container:
    python scripts/lidar_buildings_pipeline.py [--ids 17] [--dry-run] [--no-osm]
        [--allow-no-reference] [--h-min 2.5] [--max-multi 0.30] [--min-area 25]
"""
import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import urllib.parse
import urllib.request
from collections import Counter

import laspy
import numpy as np
import sqlalchemy as sa
from PIL import Image, ImageDraw
from pyproj import Transformer
from rasterio.features import rasterize, shapes
from rasterio.transform import Affine
from scipy import ndimage as ndi
from shapely.geometry import LineString, Polygon, shape
from shapely.ops import polygonize, transform as shp_transform, unary_union

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from app.database import SessionLocal

OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
REF_DIR = "/app/data/ref"
OUT_DIR = "/app/data"
CHIP_DIR = "/app/data/lidar_chips"

CHUNK = 2_000_000
CELL_M = 1.0
MAX_CELLS = 150_000_000
EXCLUDE = (7, 18, 9, 20)      # noise, high noise, water, ignored ground
GROUND = 2
BUILDING = 6
MIN_REF_AREA = 25.0           # reference buildings smaller than this are not scored
CONFIRMED = 0.5               # share of a footprint inside reference buildings
PARTIAL = 0.1
TOL = 2                       # relaxed-metric tolerance in cells (= metres)
CHIP_PX = 280
MAX_CHIPS = 5000

BY_KEYS = ("pixel_precision", "pixel_recall", "pixel_iou", "relaxed_precision",
           "relaxed_recall", "objects", "objects_confirmed", "ref_total", "ref_found", "ref_recall")

DEFAULTS = {
    "h_min": 2.5,        # m above ground
    "max_multi": 0.30,   # share of non-ground points that are multi-return (3x3 cells)
    "max_rough": 0.30,   # share of rough cells (5x5 cells)
    "spread_m": 0.5,     # within-cell vertical std above which a cell counts as rough
    "min_area": 25.0,    # m2
}

SENSITIVITY = [
    ("default", {}),
    ("height >= 2.0 m", {"h_min": 2.0}),
    ("height >= 3.5 m", {"h_min": 3.5}),
    ("multi-return <= 0.15", {"max_multi": 0.15}),
    ("multi-return <= 0.50", {"max_multi": 0.50}),
    ("no roughness test", {"max_rough": 1.01}),
]

MISS_REASONS = {
    "height": "lower than the height threshold",
    "multi": "mostly multi-return (vegetation-like or complex roof)",
    "rough": "rough surface",
    "cleanup": "passes all tests, lost in clean-up (thin or small)",
}


# ---------------------------------------------------------
# Units and CRS
# ---------------------------------------------------------

def unit_factors(crs):
    axes = list(crs.axis_info)
    h = float(axes[0].unit_conversion_factor) if axes else 1.0
    if len(axes) >= 3:
        return h, float(axes[-1].unit_conversion_factor), True
    return h, h, False


def horizontal_crs(crs):
    try:
        if crs.is_compound:
            return crs.sub_crs_list[0]
    except Exception:
        pass
    return crs


def disk(r):
    y, x = np.ogrid[-r:r + 1, -r:r + 1]
    return (x * x + y * y) <= r * r


# ---------------------------------------------------------
# Reading the point cloud into 1 m rasters
# ---------------------------------------------------------

def update_max(dsm, flat, z):
    order = np.lexsort((z, flat))
    f, zz = flat[order], z[order]
    last = np.ones(len(f), bool)
    last[:-1] = f[1:] != f[:-1]
    idx = f[last]
    dsm[idx] = np.maximum(dsm[idx], zz[last])


def read_tile(path):
    with laspy.open(path) as reader:
        header = reader.header
        crs = header.parse_crs()
        if crs is None:
            raise ValueError("no CRS in the LAS header")

        hf, vf, v_known = unit_factors(crs)
        cell = CELL_M / hf
        xmin, ymin = float(header.mins[0]), float(header.mins[1])
        xmax, ymax = float(header.maxs[0]), float(header.maxs[1])
        W = int((xmax - xmin) / cell) + 1
        H = int((ymax - ymin) / cell) + 1
        if W * H > MAX_CELLS:
            raise ValueError(f"raster too large ({W} x {H})")

        N = W * H
        z0 = float(header.mins[2])
        g_sum, g_cnt = np.zeros(N), np.zeros(N)
        n_ng, n_multi = np.zeros(N), np.zeros(N)
        s1, s2, c6 = np.zeros(N), np.zeros(N), np.zeros(N)
        dsm = np.full(N, -np.inf, np.float32)
        classes = np.zeros(256, np.int64)
        total = 0

        for k, pts in enumerate(reader.chunk_iterator(CHUNK)):
            x, y, z = np.asarray(pts.x), np.asarray(pts.y), np.asarray(pts.z)
            cls = np.asarray(pts.classification).astype(np.int64)
            nret = np.asarray(pts.number_of_returns).astype(np.int64)
            total += len(x)
            classes += np.bincount(cls, minlength=256)[:256]

            ok = np.isfinite(x) & np.isfinite(y) & np.isfinite(z) & ~np.isin(cls, EXCLUDE)
            if not ok.any():
                continue
            x, y, z, cls, nret = x[ok], y[ok], z[ok], cls[ok], nret[ok]

            ix = np.clip(((x - xmin) / cell).astype(np.int64), 0, W - 1)
            iy = np.clip(((ymax - y) / cell).astype(np.int64), 0, H - 1)
            flat = iy * W + ix

            g = cls == GROUND
            if g.any():
                g_sum += np.bincount(flat[g], weights=z[g], minlength=N)
                g_cnt += np.bincount(flat[g], minlength=N)

            ng = ~g
            if ng.any():
                f, zz = flat[ng], z[ng] - z0
                n_ng += np.bincount(f, minlength=N)
                n_multi += np.bincount(f[nret[ng] > 1], minlength=N)
                s1 += np.bincount(f, weights=zz, minlength=N)
                s2 += np.bincount(f, weights=zz * zz, minlength=N)

            b = cls == BUILDING
            if b.any():
                c6 += np.bincount(flat[b], minlength=N)

            update_max(dsm, flat, z.astype(np.float32))

            if (k + 1) % 10 == 0:
                print(f"    {total:,} points read")

    return {
        "crs": crs, "hf": hf, "vf": vf, "v_known": v_known, "cell": cell,
        "xmin": xmin, "xmax": xmax, "ymin": ymin, "ymax": ymax, "H": H, "W": W,
        "transform": Affine(cell, 0.0, xmin, 0.0, -cell, ymax),
        "g_sum": g_sum.reshape(H, W), "g_cnt": g_cnt.reshape(H, W),
        "n_ng": n_ng.reshape(H, W), "n_multi": n_multi.reshape(H, W),
        "s1": s1.reshape(H, W), "s2": s2.reshape(H, W), "c6": c6.reshape(H, W),
        "dsm": dsm.reshape(H, W), "classes": classes, "total": total,
    }


def fill_nearest(a):
    nan = np.isnan(a)
    if not nan.any():
        return a
    idx = ndi.distance_transform_edt(nan, return_distances=False, return_indices=True)
    return a[tuple(idx)]


def features(t):
    vf = t["vf"]
    cnt_g = t["g_cnt"]
    if cnt_g.sum() == 0:
        raise ValueError("no ground points (class 2): the tile is not ground-classified")

    dtm = np.where(cnt_g > 0, t["g_sum"] / np.maximum(cnt_g, 1), np.nan)
    dtm = ndi.median_filter(fill_nearest(dtm), size=5)
    dsm = np.where(np.isfinite(t["dsm"]), t["dsm"], dtm)
    ndsm = (dsm - dtm) * vf

    n_ng = t["n_ng"]
    ng_mean = ndi.uniform_filter(n_ng, 3, mode="nearest")
    multi = ndi.uniform_filter(t["n_multi"], 3, mode="nearest")
    mf = np.where(ng_mean > 0.5, multi / np.maximum(ng_mean, 1e-9), 0.0)

    n = np.maximum(n_ng, 1.0)
    var = np.maximum(t["s2"] / n - (t["s1"] / n) ** 2, 0.0)
    spread = np.where(n_ng >= 3, np.sqrt(var) * vf, 0.0)

    return {"ndsm": ndsm, "mf": mf, "spread": spread, "dsm_m": dsm * vf}


def hillshade(dsm_m, az=315.0, alt=45.0):
    gr, gc = np.gradient(dsm_m.astype(np.float64))   # rows run south, columns run east
    gx, gn = gc, -gr
    a, h = np.radians(az), np.radians(alt)
    lx, ly, lz = np.sin(a) * np.cos(h), np.cos(a) * np.cos(h), np.sin(h)
    shade = (-gx * lx - gn * ly + lz) / np.sqrt(gx * gx + gn * gn + 1.0)
    return np.clip(shade, 0, 1)


# ---------------------------------------------------------
# Detection
# ---------------------------------------------------------

def clean(mask, min_area):
    s = np.ones((3, 3), bool)
    mask = ndi.binary_fill_holes(ndi.binary_opening(mask, s))
    labels, n = ndi.label(mask, s)
    if n == 0:
        return labels.astype(np.int32)
    area = ndi.sum(mask, labels, np.arange(1, n + 1)) * CELL_M * CELL_M
    keep = np.concatenate(([False], area >= min_area))
    labels, _ = ndi.label(keep[labels], s)
    return labels.astype(np.int32)


def detect_geometry(feat, P):
    rough = ndi.uniform_filter(
        (feat["spread"] > P["spread_m"]).astype(np.float32), 5, mode="nearest"
    )
    cand = (
        (feat["ndsm"] >= P["h_min"])
        & (feat["mf"] <= P["max_multi"])
        & (rough <= P["max_rough"])
    )
    return clean(cand, P["min_area"])


def overlap_frac(labels, mask):
    n = int(labels.max())
    if not n:
        return np.zeros(0)
    flat = labels.ravel()
    area = np.bincount(flat, minlength=n + 1)[1:]
    inside = np.bincount(flat, weights=mask.ravel().astype(float), minlength=n + 1)[1:]
    return inside / np.maximum(area, 1)


# ---------------------------------------------------------
# Reference buildings: OpenStreetMap (Overpass) and Overture Maps (S3)
# ---------------------------------------------------------

def overpass_query(query):
    last = None
    for attempt in range(3):
        for url in OVERPASS:
            try:
                req = urllib.request.Request(
                    url,
                    data=urllib.parse.urlencode({"data": query}).encode(),
                    headers={"User-Agent": "sensor-fusion-platform/1.0"},
                )
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = json.load(resp)
                if data.get("remark") and not data.get("elements"):
                    raise RuntimeError(data["remark"])
                return data
            except Exception as exc:
                last = exc
        time.sleep(10 * (attempt + 1))
    raise last


def fetch_osm(obs_id, south, west, north, east, n=2):
    """OSM buildings (ways and multipolygon relations) in n x n sub-boxes, each cached."""
    elements, seen = [], set()
    os.makedirs(REF_DIR, exist_ok=True)

    for i in range(n):
        for j in range(n):
            s = south + (north - south) * i / n
            nn = south + (north - south) * (i + 1) / n
            w = west + (east - west) * j / n
            e = west + (east - west) * (j + 1) / n
            cache = f"{REF_DIR}/osm_v3_{obs_id}_{i}_{j}.json"

            if os.path.isfile(cache):
                with open(cache, encoding="utf-8") as f:
                    data = json.load(f)
            else:
                bx = f"({s:.6f},{w:.6f},{nn:.6f},{e:.6f})"
                data = overpass_query(
                    f'[out:json][timeout:90];(way["building"]{bx};relation["building"]{bx};);out geom;'
                )
                with open(cache, "w", encoding="utf-8") as f:
                    json.dump(data, f)

            for el in data.get("elements", []):
                key = (el.get("type"), el.get("id"))
                if key not in seen:
                    seen.add(key)
                    elements.append(el)

    return elements


def get_osm(obs_id, south, west, north, east):
    try:
        return fetch_osm(obs_id, south, west, north, east), ""
    except Exception as exc:
        old = f"{REF_DIR}/osm_buildings_{obs_id}.json"
        if os.path.isfile(old):
            with open(old, encoding="utf-8") as f:
                els = json.load(f).get("elements", [])
            return els, (f"live download failed ({type(exc).__name__}); used an older cache "
                         "with ways only (no multipolygon relations)")
        raise


def element_polygon(el):
    if el.get("type") == "way":
        g = el.get("geometry") or []
        if len(g) < 4:
            return None
        ring = [(p["lon"], p["lat"]) for p in g]
        if ring[0] != ring[-1]:
            return None
        poly = Polygon(ring)

    elif el.get("type") == "relation":
        outers, inners = [], []
        for m in el.get("members", []):
            g = m.get("geometry")
            if m.get("type") != "way" or not g or len(g) < 2:
                continue
            line = LineString([(p["lon"], p["lat"]) for p in g])
            (inners if m.get("role") == "inner" else outers).append(line)
        if not outers:
            return None
        parts = list(polygonize(unary_union(outers)))
        if not parts:
            return None
        poly = unary_union(parts)
        if inners:
            holes = list(polygonize(unary_union(inners)))
            if holes:
                poly = poly.difference(unary_union(holes))
    else:
        return None

    if not poly.is_valid:
        poly = poly.buffer(0)
    if poly.is_empty or poly.geom_type not in ("Polygon", "MultiPolygon"):
        return None
    return poly


def fetch_overture(obs_id, south, west, north, east):
    cache = f"{REF_DIR}/overture_buildings_{obs_id}.geojson"

    if not (os.path.isfile(cache) and os.path.getsize(cache) > 0):
        os.makedirs(REF_DIR, exist_ok=True)
        tmp = cache + ".part"
        cli_args = ["download", f"--bbox={west:.6f},{south:.6f},{east:.6f},{north:.6f}",
                    "-f", "geojson", "--type=building", "-o", tmp]
        exe = shutil.which("overturemaps")
        cmd = ([exe] if exe else
               [sys.executable, "-c", "from overturemaps.cli import cli; cli()"]) + cli_args

        res = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        if res.returncode != 0 or not os.path.isfile(tmp):
            lines = (res.stderr or res.stdout).strip().splitlines()
            raise RuntimeError(lines[-1] if lines else "the overturemaps tool failed")
        os.replace(tmp, cache)

    with open(cache, encoding="utf-8") as f:
        return json.load(f).get("features", [])


def dataset_names(props):
    s = props.get("sources")
    if isinstance(s, str):
        try:
            s = json.loads(s)
        except ValueError:
            s = []
    names = set()
    for item in s or []:
        if isinstance(item, dict) and item.get("dataset"):
            names.add(str(item["dataset"]))
    return names


def overture_polygons(features, to_crs):
    out, datasets = [], Counter()
    for k, f in enumerate(features):
        geom = f.get("geometry")
        if not geom:
            continue
        poly = shape(geom)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty or poly.geom_type not in ("Polygon", "MultiPolygon"):
            continue
        for name in dataset_names(f.get("properties") or {}) or {"unknown"}:
            datasets[name] += 1
        out.append((f"ov{k}", shp_transform(lambda x, y: to_crs.transform(x, y), poly)))
    return out, datasets


def make_ref(polys, t, feat, to_ll, relations=0):
    n = len(polys)
    if n:
        ids = rasterize(
            ((p, i + 1) for i, (_, p) in enumerate(polys)),
            out_shape=(t["H"], t["W"]), transform=t["transform"], fill=0, dtype="int32",
        )
        mx = np.full(n + 1, -np.inf)
        np.maximum.at(mx, ids.ravel(), feat["ndsm"].ravel())
        mx = mx[1:]
    else:
        ids = np.zeros((t["H"], t["W"]), np.int32)
        mx = np.zeros(0)

    return {"ids": ids, "n": n, "maxh": mx, "to_ll": to_ll, "relations": relations,
            "osm_ids": [i for i, _ in polys], "polys": [p for _, p in polys]}


def load_references(t, feat, obs_id):
    """Returns the merged reference, each reference alone, and notes; None if all downloads failed."""
    hcrs = horizontal_crs(t["crs"])
    to_ll = Transformer.from_crs(hcrs, "EPSG:4326", always_xy=True)
    to_crs = Transformer.from_crs("EPSG:4326", hcrs, always_xy=True)

    pts = [to_ll.transform(x, y) for x in (t["xmin"], t["xmax"]) for y in (t["ymin"], t["ymax"])]
    west, east = min(p[0] for p in pts), max(p[0] for p in pts)
    south, north = min(p[1] for p in pts), max(p[1] for p in pts)
    m = 0.0005
    south, west, north, east = south - m, west - m, north + m, east + m

    notes = []
    osm_polys, relations = None, 0
    try:
        els, note = get_osm(obs_id, south, west, north, east)
        if note:
            notes.append("OpenStreetMap: " + note)
        osm_polys = []
        for el in els:
            poly = element_polygon(el)
            if poly is None:
                continue
            if el.get("type") == "relation":
                relations += 1
            osm_polys.append((f"{el['type'][0]}{el['id']}",
                              shp_transform(lambda x, y: to_crs.transform(x, y), poly)))
    except Exception as exc:
        notes.append(f"OpenStreetMap unavailable ({type(exc).__name__}: {exc})")

    ov_polys, datasets = None, Counter()
    try:
        feats = fetch_overture(obs_id, south, west, north, east)
        ov_polys, datasets = overture_polygons(feats, to_crs)
    except Exception as exc:
        notes.append(f"Overture Maps unavailable ({type(exc).__name__}: {exc})")

    if osm_polys is None and ov_polys is None:
        for n_ in notes:
            print("  " + n_)
        return None

    by = {}
    if osm_polys is not None:
        by["osm"] = make_ref(osm_polys, t, feat, to_ll, relations)
    if ov_polys is not None:
        by["overture"] = make_ref(ov_polys, t, feat, to_ll)

    dropped = 0
    if len(by) == 2:
        fr = overlap_frac(by["overture"]["ids"], by["osm"]["ids"] > 0)
        keep = [k for k in range(len(ov_polys)) if not (k < len(fr) and fr[k] >= CONFIRMED)]
        dropped = len(ov_polys) - len(keep)
        union = make_ref(osm_polys + [ov_polys[k] for k in keep], t, feat, to_ll, relations)
    else:
        union = next(iter(by.values()))

    names = {"osm": "OpenStreetMap", "overture": "Overture Maps"}
    union = dict(union)
    union["label"] = " + ".join(names[k] for k in by)

    return {
        "union": union, "by": by, "notes": notes,
        "osm_count": None if osm_polys is None else len(osm_polys),
        "overture_count": None if ov_polys is None else len(ov_polys),
        "relations": relations, "dropped": dropped,
        "summary": {
            "osm_buildings": None if osm_polys is None else len(osm_polys),
            "osm_relations": relations,
            "overture_buildings": None if ov_polys is None else len(ov_polys),
            "overture_datasets": dict(datasets),
            "overture_duplicates_of_osm_dropped": dropped,
            "notes": notes,
        },
    }


# ---------------------------------------------------------
# Evaluation
# ---------------------------------------------------------

def evaluate(labels, ref, h_min):
    pred = labels > 0
    refmask = ref["ids"] > 0
    tp = int((pred & refmask).sum())
    fp = int((pred & ~refmask).sum())
    fn = int((~pred & refmask).sum())

    def div(a, b):
        return round(a / b, 3) if b else None

    n = int(labels.max())
    frac = overlap_frac(labels, refmask)
    conf = int((frac >= CONFIRMED).sum())
    part = int(((frac >= PARTIAL) & (frac < CONFIRMED)).sum())

    ids = ref["ids"].ravel()
    m = ref["n"]
    cnt = np.bincount(ids, minlength=m + 1)[1:]
    hit = np.bincount(ids, weights=pred.ravel().astype(float), minlength=m + 1)[1:]
    cov = hit / np.maximum(cnt, 1)
    area_m2 = cnt * CELL_M * CELL_M
    big = area_m2 >= MIN_REF_AREA
    found = big & (cov >= CONFIRMED)
    missed = big & (cov < CONFIRMED)
    low = missed & (ref["maxh"] < h_min)

    d = disk(TOL)
    pred_d = ndi.binary_dilation(pred, d)
    ref_d = ndi.binary_dilation(refmask, d)
    rp = int((pred & ref_d).sum())
    rr = int((refmask & pred_d).sum())
    hit_d = np.bincount(ids, weights=pred_d.ravel().astype(float), minlength=m + 1)[1:]
    found_d = big & (hit_d / np.maximum(cnt, 1) >= CONFIRMED)

    by_size = {}
    for lo, hi, name in ((25, 50, "25-50 m2"), (50, 200, "50-200 m2"), (200, 1e12, ">= 200 m2")):
        sel = big & (area_m2 >= lo) & (area_m2 < hi)
        by_size[name] = [int((sel & found).sum()), int(sel.sum())]

    metrics = {
        "reference": "reference buildings",
        "reference_buildings": int(m),
        "pixel_precision": div(tp, tp + fp),
        "pixel_recall": div(tp, tp + fn),
        "pixel_iou": div(tp, tp + fp + fn),
        "pixel_f1": div(2 * tp, 2 * tp + fp + fn),
        "relaxed_tolerance_m": TOL,
        "relaxed_precision": div(rp, tp + fp),
        "relaxed_recall": div(rr, tp + fn),
        "objects": n,
        "objects_confirmed": conf,
        "objects_partial": part,
        "objects_not_in_osm": n - conf - part,
        "objects_confirmed_share": div(conf, n),
        "ref_total": int(big.sum()),
        "ref_found": int(found.sum()),
        "ref_found_relaxed": int(found_d.sum()),
        "ref_recall": div(int(found.sum()), int(big.sum())),
        "ref_missed": int(missed.sum()),
        "ref_missed_below_height_threshold": int(low.sum()),
        "recall_by_size": by_size,
    }
    return metrics, frac, cov, area_m2, missed


def fmt(v):
    return "n/a" if v is None else f"{v:.3f}"


def show(name, m):
    print(f"\n  {name}")
    print(f"    pixels vs reference: precision {fmt(m['pixel_precision'])}, recall {fmt(m['pixel_recall'])}, "
          f"IoU {fmt(m['pixel_iou'])}")
    print(f"    relaxed (+-{m['relaxed_tolerance_m']} m): precision {fmt(m['relaxed_precision'])}, "
          f"recall {fmt(m['relaxed_recall'])}")
    print(f"    footprints: {m['objects']} (inside reference buildings {m['objects_confirmed']}, "
          f"partly {m['objects_partial']}, not in reference {m['objects_not_in_osm']})")
    print(f"    reference buildings >= {MIN_REF_AREA:g} m2 found: {m['ref_found']}/{m['ref_total']} "
          f"(recall {fmt(m['ref_recall'])}); within +-{m['relaxed_tolerance_m']} m: "
          f"{m['ref_found_relaxed']}/{m['ref_total']}; missed {m['ref_missed']}, of which lower than "
          f"the height threshold: {m['ref_missed_below_height_threshold']}")
    print("    recall by size: " + ", ".join(f"{k}: {v[0]}/{v[1]}" for k, v in m["recall_by_size"].items()))


def show_refs(by):
    for name, r in by.items():
        print(f"    {name} alone: pixel precision {fmt(r['pixel_precision'])}, recall {fmt(r['pixel_recall'])}; "
              f"found {r['ref_found']}/{r['ref_total']}; footprints inside {r['objects_confirmed']}/{r['objects']}")


def miss_analysis(ref, feat, c6_mask, P, missed):
    ids = ref["ids"].ravel()
    n = ref["n"]
    cnt = np.maximum(np.bincount(ids, minlength=n + 1)[1:], 1)

    def share(cond):
        return np.bincount(ids, weights=cond.ravel().astype(float), minlength=n + 1)[1:] / cnt

    rough = ndi.uniform_filter((feat["spread"] > P["spread_m"]).astype(np.float32), 5, mode="nearest")
    tall = share(feat["ndsm"] >= P["h_min"])
    single = share(feat["mf"] <= P["max_multi"])
    smooth = share(rough <= P["max_rough"])
    c6 = share(c6_mask)

    reason = [""] * n
    tally = {k: [0, 0] for k in MISS_REASONS}
    for i in np.nonzero(missed)[0]:
        if tall[i] < 0.5:
            k = "height"
        elif single[i] < 0.5:
            k = "multi"
        elif smooth[i] < 0.5:
            k = "rough"
        else:
            k = "cleanup"
        reason[i] = k
        tally[k][0] += 1
        tally[k][1] += int(c6[i] >= CONFIRMED)

    print(f"\n  Why reference buildings were missed ({int(missed.sum())} missed; "
          "first failing test, in this order):")
    for k, label in MISS_REASONS.items():
        print(f"    {label:<54}{tally[k][0]:>4}   (provider class 6 covers {tally[k][1]})")
    return reason


def shift_diagnostic(labels, ref, rng=8):
    pred = labels > 0
    refmask = ref["ids"] > 0
    ps = int(pred.sum())

    def iou(r):
        inter = int((pred & r).sum())
        union = ps + int(r.sum()) - inter
        return inter / union if union else 0.0

    base = iou(refmask)
    best = (0, 0, base)
    for dy in range(-rng, rng + 1):
        rolled = np.roll(refmask, dy, axis=0)
        for dx in range(-rng, rng + 1):
            v = iou(np.roll(rolled, dx, axis=1))
            if v > best[2]:
                best = (dx, dy, v)

    dx, dy, v = best
    print(f"\n  Registration check (diagnostic only; metrics above are NOT shifted): moving the reference "
          f"layer {dx:+d} m east and {dy:+d} m south would change the pixel IoU from {base:.3f} to {v:.3f}")


# ---------------------------------------------------------
# Vectorising, storing and image chips
# ---------------------------------------------------------

def objects_from_labels(labels, ndsm, t, to_ll, osm_frac, other_frac, has_ref):
    hf = t["hf"]
    heights = {}
    for i, sl in enumerate(ndi.find_objects(labels), start=1):
        if sl is None:
            continue
        sel = labels[sl] == i
        heights[i] = float(np.percentile(ndsm[sl][sel], 95))

    out = []
    for geom, val in shapes(labels.astype(np.int32), mask=labels > 0,
                            transform=t["transform"], connectivity=8):
        i = int(val)
        poly = shape(geom).simplify(0.3 / hf, preserve_topology=True)
        parts = list(poly.geoms) if poly.geom_type == "MultiPolygon" else [poly]

        for part in parts:
            if part.is_empty or part.geom_type != "Polygon" or part.area * hf * hf < 1.0:
                continue
            ll = shp_transform(lambda x, y: to_ll.transform(x, y), Polygon(part.exterior))

            if not has_ref:
                status, osm = "no_reference", None
            else:
                osm = float(osm_frac[i - 1])
                status = ("osm_confirmed" if osm >= CONFIRMED
                          else "osm_partial" if osm >= PARTIAL else "not_in_osm")
                if status == "not_in_osm" and float(other_frac[i - 1]) >= CONFIRMED:
                    status = "other_method"

            out.append({
                "label": i, "wkt": ll.wkt, "area": float(part.area * hf * hf),
                "height": heights.get(i), "status": status, "osm": osm,
                "other": float(other_frac[i - 1]),
            })
    return out


def store(db, obs_id, method, objs, metrics):
    old = [r[0] for r in db.execute(
        sa.text("SELECT id FROM lidar_buildings WHERE observation_id = :o AND method = :m"),
        {"o": obs_id, "m": method},
    )]
    for i in old:
        try:
            os.remove(os.path.join(CHIP_DIR, f"{i}.png"))
        except OSError:
            pass

    db.execute(
        sa.text("DELETE FROM lidar_buildings WHERE observation_id = :o AND method = :m"),
        {"o": obs_id, "m": method},
    )

    ids = []
    for x in objs:
        ids.append(db.execute(
            sa.text(
                """
                INSERT INTO lidar_buildings
                    (observation_id, method, footprint, area_m2, height_m, status,
                     osm_overlap, provider_overlap)
                VALUES (:o, :m, ST_SetSRID(ST_GeomFromText(:wkt), 4326), :a, :h, :s, :ov, :pv)
                RETURNING id
                """
            ),
            {"o": obs_id, "m": method, "wkt": x["wkt"], "a": x["area"], "h": x["height"],
             "s": x["status"], "ov": x["osm"], "pv": x["other"]},
        ).scalar())

    db.execute(
        sa.text(
            """
            INSERT INTO lidar_evaluation (observation_id, method, metrics)
            VALUES (:o, :m, CAST(:j AS jsonb))
            ON CONFLICT (observation_id, method)
            DO UPDATE SET metrics = EXCLUDED.metrics, updated_at = now()
            """
        ),
        {"o": obs_id, "m": method, "j": json.dumps(metrics)},
    )
    db.commit()
    return ids


def render_chip(sl, labels, label_id, ndsm, shade, ref_mask, path):
    H, W = labels.shape
    r0, r1, c0, c1 = sl[0].start, sl[0].stop, sl[1].start, sl[1].stop
    side = min(int(max(60, 1.8 * max(r1 - r0, c1 - c0))), H, W)
    a = int(min(max((r0 + r1) // 2 - side // 2, 0), H - side))
    b = int(min(max((c0 + c1) // 2 - side // 2, 0), W - side))
    win = (slice(a, a + side), slice(b, b + side))

    def up(arr):
        return np.asarray(Image.fromarray(arr).resize((CHIP_PX, CHIP_PX), Image.NEAREST))

    sh = up((np.nan_to_num(shade[win]) * 255).astype(np.uint8))
    hh = np.clip(np.nan_to_num(ndsm[win]), 0, None)
    hmax = max(10.0, float(np.percentile(hh, 99)))
    hu = up((np.clip(hh / hmax, 0, 1) * 255).astype(np.uint8)).astype(np.float32) / 255.0

    stops = np.array([[10, 20, 90], [0, 150, 255], [255, 230, 0], [255, 60, 0]], np.float32)
    pos = np.linspace(0, 1, len(stops))
    height_rgb = np.stack([np.interp(hu, pos, stops[:, c]) for c in range(3)], axis=-1).astype(np.uint8)
    shade_rgb = np.stack([sh, sh, sh], axis=-1)

    lab = labels[win]
    mine = up((lab == label_id).astype(np.uint8)) > 0
    others = up(((lab > 0) & (lab != label_id)).astype(np.uint8)) > 0
    refm = up(ref_mask[win].astype(np.uint8)) > 0

    def edge(m):
        return m & ~ndi.binary_erosion(m, iterations=2)

    panels = []
    for base in (shade_rgb, height_rgb):
        img = base.copy()
        img[edge(refm)] = (0, 255, 255)
        img[edge(others)] = (200, 200, 200)
        img[edge(mine)] = (255, 235, 59)
        panels.append(img)

    sheet = np.zeros((CHIP_PX + 18, 2 * CHIP_PX, 3), np.uint8)
    sheet[:CHIP_PX, :CHIP_PX] = panels[0]
    sheet[:CHIP_PX, CHIP_PX:] = panels[1]

    img = Image.fromarray(sheet)
    ImageDraw.Draw(img).text(
        (4, CHIP_PX + 3),
        f"hillshade | height above ground 0-{hmax:.0f} m | {side} m square, north up",
        fill=(220, 220, 220),
    )
    img.save(path)


def write_chips(ids, objs, labels, ndsm, shade, ref_mask):
    os.makedirs(CHIP_DIR, exist_ok=True)
    slices = ndi.find_objects(labels)
    ok = bad = 0

    for bid, o in list(zip(ids, objs))[:MAX_CHIPS]:
        sl = slices[o["label"] - 1]
        if sl is None:
            bad += 1
            continue
        try:
            render_chip(sl, labels, o["label"], ndsm, shade, ref_mask,
                        os.path.join(CHIP_DIR, f"{bid}.png"))
            ok += 1
        except Exception:
            bad += 1

    print(f"    image chips: {ok} written" + (f", {bad} failed" if bad else ""))


# ---------------------------------------------------------
# One tile
# ---------------------------------------------------------

def process(db, obs_id, acquired_at, path, args):
    print(f"\n=== LiDAR observation {obs_id} (survey year {acquired_at:%Y}) {os.path.basename(path)}")
    t0 = time.time()
    t = read_tile(path)
    print(f"  {t['total']:,} points read in {time.time() - t0:.0f} s; grid {t['W']} x {t['H']} cells of 1 m")
    print("  classes (code:points): " + ", ".join(f"{c}:{int(n):,}" for c, n in enumerate(t["classes"]) if n))
    print(f"  units: horizontal {t['hf']:.4f} m, vertical {t['vf']:.4f} m"
          + ("" if t["v_known"] else "  (vertical ASSUMED equal to horizontal: check the heights below)"))

    feat = features(t)
    shade = hillshade(feat["dsm_m"])
    print(f"  height above ground: 99.9th percentile {np.percentile(feat['ndsm'], 99.9):.1f} m "
          "(sanity check: plausible building heights?)")

    P = {**DEFAULTS, "h_min": args.h_min, "max_multi": args.max_multi, "min_area": args.min_area}
    geom_labels = detect_geometry(feat, P)
    c6_mask = t["c6"] >= 2
    c6_labels = clean(c6_mask, P["min_area"]) if c6_mask.any() else None
    if c6_labels is None:
        print("  no class 6 points in this tile: the provider method is skipped")

    refs = None
    if not args.no_osm:
        refs = load_references(t, feat, obs_id)
        if refs is None and not args.allow_no_reference:
            print("  Reference buildings unavailable: this tile is skipped and its stored results are left "
                  "unchanged (--allow-no-reference stores footprints without a reference).")
            return

    ref = refs["union"] if refs else None
    to_ll = (ref or {}).get("to_ll") or Transformer.from_crs(
        horizontal_crs(t["crs"]), "EPSG:4326", always_xy=True
    )

    if refs:
        def n_or_na(v):
            return "n/a" if v is None else str(v)

        print(f"  Reference: {ref['label']}. OSM buildings {n_or_na(refs['osm_count'])} "
              f"({refs['relations']} multipolygon relations); Overture buildings "
              f"{n_or_na(refs['overture_count'])} ({refs['dropped']} duplicates of OSM dropped in the merge)")
        ds = refs["summary"]["overture_datasets"]
        if ds:
            print("  Overture features per source dataset: "
                  + ", ".join(f"{k}: {v}" for k, v in sorted(ds.items(), key=lambda kv: -kv[1])))
        for note in refs["notes"]:
            print("  NOTE: " + note)
        print(f"  The references are current OSM and the latest Overture release; the survey is from "
              f"{acquired_at:%Y}, so changes since then count against both methods")

    ref_mask = (ref["ids"] > 0) if ref else np.zeros(geom_labels.shape, bool)

    for method, labels, other in (
        ("lidar-ndsm", geom_labels, c6_labels),
        ("las-class6", c6_labels, geom_labels),
    ):
        if labels is None:
            continue

        other_mask = (other > 0) if other is not None else np.zeros(labels.shape, bool)
        other_frac = overlap_frac(labels, other_mask)

        if ref:
            metrics, frac, cov, area_m2, missed = evaluate(labels, ref, P["h_min"])
            metrics["reference"] = ref["label"]
            metrics["sources"] = refs["summary"]

            by = {}
            if len(refs["by"]) > 1:
                for name, r in refs["by"].items():
                    mm = evaluate(labels, r, P["h_min"])[0]
                    by[name] = {k: mm[k] for k in BY_KEYS}
            metrics["by_reference"] = by

            show(method, metrics)
            show_refs(by)

            reason = [""] * ref["n"]
            if method == "lidar-ndsm":
                reason = miss_analysis(ref, feat, c6_mask, P, missed)
                shift_diagnostic(labels, ref)

            csv_path = f"{OUT_DIR}/lidar_missed_ref_{obs_id}_{method}.csv"
            with open(csv_path, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["ref_id", "area_m2", "coverage", "max_height_m", "reason", "lat", "lon"])
                for i in np.nonzero(missed)[0]:
                    c = ref["polys"][i].centroid
                    lon, lat = to_ll.transform(c.x, c.y)
                    w.writerow([ref["osm_ids"][i], f"{area_m2[i]:.0f}", f"{cov[i]:.2f}",
                                f"{ref['maxh'][i]:.1f}", reason[i], f"{lat:.6f}", f"{lon:.6f}"])
        else:
            frac = np.zeros(int(labels.max()))
            metrics = {"reference": None, "objects": int(labels.max())}
            print(f"\n  {method}: {metrics['objects']} footprints (no reference available)")

        objs = objects_from_labels(labels, feat["ndsm"], t, to_ll, frac, other_frac, ref is not None)
        metrics["params"] = P if method == "lidar-ndsm" else {"min_area": P["min_area"]}
        metrics["vertical_unit_assumed"] = not t["v_known"]

        counts = Counter(o["status"] for o in objs)
        print("    status: " + ", ".join(f"{k} {v}" for k, v in counts.items()))

        if not args.dry_run:
            ids = store(db, obs_id, method, objs, metrics)
            print(f"    stored {len(objs)} footprints")
            write_chips(ids, objs, labels, feat["ndsm"], shade, ref_mask)

    if ref:
        print("\n  Sensitivity of our detector (fixed settings, reported not tuned):")
        print(f"    {'setting':<24}{'pixel P':>9}{'pixel R':>9}{'IoU':>7}{'inside':>9}{'found':>11}")
        for name, over in SENSITIVITY:
            lab = detect_geometry(feat, {**P, **over})
            m, *_ = evaluate(lab, ref, over.get("h_min", P["h_min"]))
            print(f"    {name:<24}{fmt(m['pixel_precision']):>9}{fmt(m['pixel_recall']):>9}"
                  f"{fmt(m['pixel_iou']):>7}{fmt(m['objects_confirmed_share']):>9}"
                  f"{str(m['ref_found']) + '/' + str(m['ref_total']):>11}")

    if args.dry_run:
        print("\n  Dry run: database untouched.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", type=int, nargs="+", default=None)
    ap.add_argument("--no-osm", action="store_true", help="skip every reference (footprints only)")
    ap.add_argument("--allow-no-reference", action="store_true",
                    help="store footprints even when no reference could be downloaded")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--h-min", type=float, default=DEFAULTS["h_min"])
    ap.add_argument("--max-multi", type=float, default=DEFAULTS["max_multi"])
    ap.add_argument("--min-area", type=float, default=DEFAULTS["min_area"])
    args = ap.parse_args()

    db = SessionLocal()
    try:
        scenes = db.execute(
            sa.text("SELECT observation_id, acquired_at, file_path FROM observations "
                    "WHERE sensor_id = 3 ORDER BY observation_id")
        ).all()
        if args.ids:
            scenes = [s for s in scenes if s[0] in args.ids]
        print(f"{len(scenes)} LiDAR observation(s)")

        for obs_id, acquired_at, path in scenes:
            if not os.path.isfile(path):
                print(f"\n=== LiDAR observation {obs_id}: file not found, skipped ({path})")
                continue
            try:
                process(db, obs_id, acquired_at, path, args)
            except Exception as exc:
                db.rollback()
                print(f"  FAILED: {type(exc).__name__}: {exc}")
                print("  " + "  ".join(traceback.format_exc().strip().splitlines()[-3:]))
    finally:
        db.close()


if __name__ == "__main__":
    main()