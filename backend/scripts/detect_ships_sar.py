
"""Detects ships in a Sentinel-1 GRD scene using a local z-score threshold
(not a calibrated CFAR) and stores them as detections.

Run inside the backend container:
    python scripts/detect_ships_sar.py <observation_id> [--pol VV] [--k 5.0]
                                       [--land-file /app/data/ref/ne_10m_land.geojson]
                                       [--land-buffer-m 1000]
                                       [--sea-db DB] [--dry-run]
                                       [--mask-preview]
                                       [--export-csv /app/data/ships.csv]
"""

import argparse
import csv
import glob
import os
import sys
import gzip
import json

import numpy as np  # type: ignore[reportMissingImports]
import rasterio  # type: ignore[reportMissingImports]
import sqlalchemy as sa  # type: ignore[reportMissingImports]
from PIL import Image, ImageDraw  # type: ignore[reportMissingImports]
from rasterio.windows import Window  # type: ignore[reportMissingImports]
from scipy import ndimage as ndi  # type: ignore[reportMissingImports]

import shapely  # type: ignore[reportMissingImports]
from pyproj import Geod  # type: ignore[reportMissingImports]
from shapely.geometry import box, shape  # type: ignore[reportMissingImports]
from shapely.ops import unary_union  # type: ignore[reportMissingImports]

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import SessionLocal
from app.models.observation import Observation


MODEL = "zscore-s1"      # not a calibrated CFAR; was labelled "cfar-s1"
LEGACY_MODELS = ("cfar-s1",)

F = 16
STRIP = 1024
COAST_BUFFER = 3
MIN_WATER_CELLS = 1500
BLOCK = 2048
GUARD = 41
BG = 91
MIN_CONTRAST_DB = 6.0
MIN_AREA_PX = 3
MAX_AREA_PX = 3000

SHEET_PATH = "/app/data/sar_ship_sheet_{}.png"


# ---------------------------------------------------------
# Georeferencing from the GCP grid inside the GeoTIFF
# ---------------------------------------------------------

def load_gcp_grid(src):
    gcps, _ = src.gcps

    rows = np.array(sorted({g.row for g in gcps}))
    cols = np.array(sorted({g.col for g in gcps}))

    if not gcps or len(rows) * len(cols) != len(gcps):
        raise ValueError("GCPs do not form a regular grid")

    ri = {v: i for i, v in enumerate(rows)}
    ci = {v: i for i, v in enumerate(cols)}

    lon = np.empty((len(rows), len(cols)))
    lat = np.empty_like(lon)

    for g in gcps:
        lon[ri[g.row], ci[g.col]] = g.x
        lat[ri[g.row], ci[g.col]] = g.y

    return rows, cols, lon, lat


def pixel_to_lonlat(grid, r, c):
    rows, cols, lon, lat = grid

    i = np.clip(
        np.searchsorted(rows, r) - 1,
        0,
        len(rows) - 2,
    )

    j = np.clip(
        np.searchsorted(cols, c) - 1,
        0,
        len(cols) - 2,
    )

    tr = (r - rows[i]) / (rows[i + 1] - rows[i])
    tc = (c - cols[j]) / (cols[j + 1] - cols[j])

    def interp(a):
        return (
            a[i, j] * (1 - tr) * (1 - tc)
            + a[i, j + 1] * (1 - tr) * tc
            + a[i + 1, j] * tr * (1 - tc)
            + a[i + 1, j + 1] * tr * tc
        )

    return interp(lon), interp(lat)


# ---------------------------------------------------------
# Land / sea mask
# ---------------------------------------------------------

def coarse_amplitude(src):
    """Calculate mean amplitude per F x F cell."""

    H = src.height // F * F
    W = src.width // F * F

    out = np.zeros(
        (H // F, W // F),
        np.float32,
    )

    for r in range(0, H, STRIP):
        rows = min(STRIP, H - r)

        a = src.read(
            1,
            window=Window(0, r, W, rows),
        ).astype(np.float32)

        a = a.reshape(
            rows // F,
            F,
            W // F,
            F,
        )

        n = (a > 0).sum(axis=(1, 3))

        mean = a.sum(axis=(1, 3)) / np.maximum(n, 1)

        out[
            r // F:(r + rows) // F
        ] = np.where(
            n >= F * F // 2,
            mean,
            0,
        )

    return out


def otsu(values, bins=256):
    hist, edges = np.histogram(values, bins=bins)

    p = hist / hist.sum()

    centers = (edges[:-1] + edges[1:]) / 2

    w0 = np.cumsum(p)
    m = np.cumsum(p * centers)

    with np.errstate(divide="ignore", invalid="ignore"):
        between = (
            (m[-1] * w0 - m) ** 2
            / (w0 * (1 - w0))
        )

    return float(centers[np.nanargmax(between)])


def sea_mask(src, override):
    amp = coarse_amplitude(src)

    valid = amp > 0

    if not valid.any():
        raise ValueError("Scene has no valid pixels")

    db = 20 * np.log10(
        np.maximum(amp, 1)
    )

    thr = (
        override
        if override is not None
        else otsu(db[valid])
    )

    sea = ndi.binary_erosion(
        valid & (db < thr),
        iterations=COAST_BUFFER,
    )

    labels, n = ndi.label(sea)

    if n:
        sizes = ndi.sum(
            sea,
            labels,
            np.arange(1, n + 1),
        )

        keep = np.concatenate(
            ([False], sizes >= MIN_WATER_CELLS)
        )

        sea = keep[labels]

    return sea, thr


def save_mask_preview(src, sea, path):
    amp = coarse_amplitude(src)

    valid = amp > 0

    db = 20 * np.log10(
        np.maximum(amp, 1)
    )

    lo, hi = (
        np.percentile(db[valid], [1, 99])
        if valid.any()
        else (0.0, 1.0)
    )

    left = (
        np.clip(
            (db - lo) / (hi - lo + 1e-6),
            0,
            1,
        ) * 255
    ).astype(np.uint8)

    left[~valid] = 0

    right = np.zeros(
        sea.shape + (3,),
        np.uint8,
    )

    right[valid] = (90, 60, 40)
    right[sea] = (40, 120, 255)

    h, w = sea.shape

    sheet = Image.new(
        "RGB",
        (2 * w + 8, h),
        (255, 255, 255),
    )

    sheet.paste(
        Image.fromarray(left).convert("RGB"),
        (0, 0),
    )

    sheet.paste(
        Image.fromarray(right),
        (w + 8, 0),
    )

    sheet.save(path)

    return path


# ---------------------------------------------------------
# Land mask from a land-polygon file (independent of the image)
# ---------------------------------------------------------

EDGE_CELLS = 3  # coarse cells (~480 m) kept clear of no-data borders


def load_land(path, bbox):
    opener = gzip.open if path.lower().endswith(".gz") else open

    with opener(path, "rt", encoding="utf-8") as f:
        data = json.load(f)

    if data.get("type") != "FeatureCollection":
        raise ValueError("Land file must be a GeoJSON FeatureCollection")

    clip = box(*bbox)
    parts = []

    for feat in data["features"]:
        geom = shape(feat["geometry"])

        if not geom.is_valid:
            geom = geom.buffer(0)

        if geom.intersects(clip):
            part = geom.intersection(clip)

            if not part.is_empty:
                parts.append(part)

    if not parts:
        return None

    land = unary_union(parts)
    shapely.prepare(land)

    return land


def pixel_spacing_m(grid):
    """Median ground spacing (azimuth, range) in metres from the GCP grid."""

    rows, cols, lon, lat = grid
    geod = Geod(ellps="WGS84")

    d_az = geod.inv(
        lon[:-1, :].ravel(), lat[:-1, :].ravel(),
        lon[1:, :].ravel(), lat[1:, :].ravel(),
    )[2]
    d_az = d_az.reshape(len(rows) - 1, len(cols)) / np.diff(rows)[:, None]

    d_rg = geod.inv(
        lon[:, :-1].ravel(), lat[:, :-1].ravel(),
        lon[:, 1:].ravel(), lat[:, 1:].ravel(),
    )[2]
    d_rg = d_rg.reshape(len(rows), len(cols) - 1) / np.diff(cols)[None, :]

    return float(np.median(d_az)), float(np.median(d_rg))


def land_polygon_sea_mask(src, grid, land_file, buffer_m):
    """Sea = valid image cells that are not land and are >= buffer_m from land."""

    amp = coarse_amplitude(src)
    valid = amp > 0

    if not valid.any():
        raise ValueError("Scene has no valid pixels")

    hc, wc = valid.shape
    _, _, glon, glat = grid

    bbox = (
        glon.min() - 0.3, glat.min() - 0.3,
        glon.max() + 0.3, glat.max() + 0.3,
    )

    land_geom = load_land(land_file, bbox)

    if land_geom is None:
        land = np.zeros(valid.shape, bool)
        dist_m = np.full(valid.shape, np.inf)
    else:
        ii, jj = np.meshgrid(np.arange(hc), np.arange(wc), indexing="ij")

        lon, lat = pixel_to_lonlat(
            grid,
            (ii.ravel() + 0.5) * F,
            (jj.ravel() + 0.5) * F,
        )

        land = shapely.contains_xy(land_geom, lon, lat).reshape(hc, wc)

        if land.any():
            az_m, rg_m = pixel_spacing_m(grid)
            dist_m = ndi.distance_transform_edt(
                ~land, sampling=(F * az_m, F * rg_m)
            )
        else:
            dist_m = np.full(valid.shape, np.inf)

    edge_ok = ndi.binary_erosion(valid, iterations=EDGE_CELLS)

    return edge_ok & ~land & (dist_m >= buffer_m), land


def build_sea_mask(src, grid, land_file, buffer_m, sea_db):
    """Returns (sea mask, one-line description). Polygon mask if a land file is given."""

    if land_file:
        sea, _ = land_polygon_sea_mask(src, grid, land_file, buffer_m)

        return sea, (
            f"Land polygon mask ({os.path.basename(land_file)}, "
            f"buffer {buffer_m:g} m); sea cells: {sea.mean():.0%} of the scene"
        )

    sea, thr = sea_mask(src, sea_db)

    return sea, (
        f"WARNING: SAR-intensity mask (threshold {thr:.1f}, uncalibrated). "
        "It is range-biased and masks bright targets; use --land-file. "
        f"Sea cells: {sea.mean():.0%} of the scene"
    )


# ---------------------------------------------------------
# Local CFAR-style detection
# ---------------------------------------------------------

def ring_mean(a):
    """Mean over the background window excluding the guard window."""

    nb = BG * BG
    ng = GUARD * GUARD

    big = ndi.uniform_filter(a, BG)
    small = ndi.uniform_filter(a, GUARD)

    return (
        big * nb - small * ng
    ) / (nb - ng)


def find_ships(src, sea, k):
    H, W = src.height, src.width

    pad = BG // 2 + 2

    structure = np.ones(
        (3, 3),
        bool,
    )

    ships = []

    for r0 in range(0, H, BLOCK):
        for c0 in range(0, W, BLOCK):

            r1 = min(r0 + BLOCK, H)
            c1 = min(c0 + BLOCK, W)

            rs = max(0, r0 - pad)
            rend = min(H, r1 + pad)

            cs = max(0, c0 - pad)
            cend = min(W, c1 + pad)

            ri = np.minimum(
                np.arange(rs, rend) // F,
                sea.shape[0] - 1,
            )

            ci = np.minimum(
                np.arange(cs, cend) // F,
                sea.shape[1] - 1,
            )

            sea_w = sea[np.ix_(ri, ci)]

            if not sea_w[
                r0 - rs:r1 - rs,
                c0 - cs:c1 - cs,
            ].any():
                continue

            amp = src.read(
                1,
                window=Window.from_slices(
                    (rs, rend),
                    (cs, cend),
                ),
            ).astype(np.float32)

            valid = amp > 0

            if valid.mean() < 0.2:
                continue

            db = 20 * np.log10(
                np.maximum(amp, 1)
            )

            db[~valid] = db[valid].mean()

            db -= db.mean()

            mu = ring_mean(db)

            sd = np.sqrt(
                np.maximum(
                    ring_mean(db * db) - mu * mu,
                    0.25,
                )
            )

            z = (db - mu) / sd

            hit = (
                (z > k)
                & (db - mu > MIN_CONTRAST_DB)
                & sea_w
                & valid
            )

            hit = ndi.binary_closing(
                hit,
                structure,
            )

            labels, n = ndi.label(
                hit,
                structure,
            )

            if n == 0:
                continue

            idx = np.arange(1, n + 1)

            areas = ndi.sum(
                hit,
                labels,
                idx,
            )

            peaks = ndi.maximum(
                z,
                labels,
                idx,
            )

            centres = ndi.center_of_mass(
                hit,
                labels,
                idx,
            )

            for area, peak, (cy, cx) in zip(
                areas,
                peaks,
                centres,
            ):

                row = rs + cy
                col = cs + cx

                if (
                    MIN_AREA_PX <= area <= MAX_AREA_PX
                    and r0 <= row < r1
                    and c0 <= col < c1
                ):
                    ships.append({
                        "row": row,
                        "col": col,
                        "z": float(peak),
                        "area": int(area),
                    })

    return ships


# ---------------------------------------------------------
# Contact sheet
# ---------------------------------------------------------

def save_sheet(
    src,
    dets,
    path,
    start=0,
    chip=96,
    cell=192,
    cols=8,
    limit=48,
):
    dets = sorted(
        dets,
        key=lambda d: -d["z"],
    )[start:start + limit]

    if not dets:
        return None

    sheet = Image.new(
        "RGB",
        (
            cols * cell,
            int(np.ceil(len(dets) / cols)) * cell,
        ),
        (27, 33, 43),
    )

    draw = ImageDraw.Draw(sheet)

    for i, d in enumerate(dets):

        r = int(d["row"])
        c = int(d["col"])

        a = src.read(
            1,
            window=Window(
                c - chip // 2,
                r - chip // 2,
                chip,
                chip,
            ),
            boundless=True,
            fill_value=0,
        ).astype(np.float32)

        db = 20 * np.log10(
            np.maximum(a, 1)
        )

        ok = a > 0

        lo, hi = (
            np.percentile(db[ok], [5, 99.9])
            if ok.any()
            else (0.0, 1.0)
        )

        img = Image.fromarray(
            (
                np.clip(
                    (db - lo) / (hi - lo + 1e-6),
                    0,
                    1,
                ) * 255
            ).astype(np.uint8)
        ).resize(
            (cell, cell),
            Image.NEAREST,
        ).convert("RGB")

        m = cell // 2
        rad = 22

        ImageDraw.Draw(img).ellipse(
            (
                m - rad,
                m - rad,
                m + rad,
                m + rad,
            ),
            outline=(255, 235, 59),
            width=1,
        )

        x = (i % cols) * cell
        y = (i // cols) * cell

        sheet.paste(
            img,
            (x, y),
        )

        draw.rectangle(
            (x, y, x + 110, y + 12),
            fill=(0, 0, 0),
        )

        draw.text(
            (x + 2, y + 1),
            f"z={d['z']:.1f}  {d['area']}px",
            fill=(255, 255, 255),
        )

    sheet.save(path)

    return path


# ---------------------------------------------------------
# CSV export
# ---------------------------------------------------------

def export_candidates_csv(dets, observation_id, polarization, path):
    """Export all candidates, ranked by descending z-score."""

    export_dir = os.path.dirname(path)

    if export_dir:
        os.makedirs(
            export_dir,
            exist_ok=True,
        )

    ranked = sorted(
        dets,
        key=lambda d: -d["z"],
    )

    fieldnames = [
        "rank",
        "observation_id",
        "polarization",
        "row",
        "col",
        "lat",
        "lon",
        "z",
        "area",
        "conf",
    ]

    with open(
        path,
        "w",
        newline="",
        encoding="utf-8",
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=fieldnames,
        )

        writer.writeheader()

        for rank, d in enumerate(
            ranked,
            start=1,
        ):

            writer.writerow({
                "rank": rank,
                "observation_id": observation_id,
                "polarization": polarization.upper(),
                "row": d["row"],
                "col": d["col"],
                "lat": d["lat"],
                "lon": d["lon"],
                "z": d["z"],
                "area": d["area"],
                "conf": d["conf"],
            })

    print(
        f"CSV exported: {path} "
        f"({len(ranked)} candidates)"
    )


# ---------------------------------------------------------
# Main
# ---------------------------------------------------------

def main():

    ap = argparse.ArgumentParser()

    ap.add_argument(
        "observation_id",
        type=int,
    )

    ap.add_argument(
        "--pol",
        default="VV",
    )

    ap.add_argument(
        "--k",
        type=float,
        default=5.0,
        help="CFAR threshold in standard deviations",
    )

    ap.add_argument(
        "--sea-db",
        type=float,
        default=None,
        help="override the automatic land/sea threshold",
    )

    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="do not write to the database",
    )

    ap.add_argument(
        "--mask-preview",
        action="store_true",
        help="save an image of the land/sea mask",
    )

    ap.add_argument(
        "--sheet-from",
        type=int,
        default=0,
        help="rank of the first candidate on the contact sheet",
    )

    ap.add_argument(
        "--min-z",
        type=float,
        default=0.0,
        help="discard candidates with a z-score below this value",
    )

    ap.add_argument(
        "--export-csv",
        default=None,
        help="export all candidates to a CSV file",
    )

    ap.add_argument(
        "--land-file",
        default=None,
        help="GeoJSON land polygons (recommended); replaces the SAR-intensity mask",
    )

    ap.add_argument(
        "--land-buffer-m",
        type=float,
        default=1000.0,
        help="distance from land in metres below which water is not searched",
    )

    args = ap.parse_args()

    db = SessionLocal()

    try:

        obs = (
            db.query(Observation)
            .filter(
                Observation.observation_id == args.observation_id,
                Observation.sensor_id == 2,
            )
            .first()
        )

        if obs is None:
            sys.exit(
                f"Observation {args.observation_id} "
                "is not a Sentinel-1 observation."
            )

        files = glob.glob(
            os.path.join(
                obs.file_path,
                "measurement",
                f"*-{args.pol.lower()}-*.tiff",
            )
        )

        if not files:
            sys.exit(
                f"No {args.pol} measurement file "
                f"in {obs.file_path}"
            )

        with rasterio.open(files[0]) as src:

            grid = load_gcp_grid(src)

            sea, mask_text = build_sea_mask(
                src,
                grid,
                args.land_file,
                args.land_buffer_m,
                args.sea_db,
            )

            print(mask_text)

            if not sea.any():
                sys.exit("No searchable sea found.")

            if args.mask_preview:

                mask_path = (
                    f"/app/data/sar_mask_{obs.observation_id}.png"
                )

                print(
                    "Mask preview:",
                    save_mask_preview(
                        src,
                        sea,
                        mask_path,
                    ),
                )

            dets = find_ships(
                src,
                sea,
                args.k,
            )

            dets = [
                d for d in dets
                if d["z"] >= args.min_z
            ]

            print(
                f"{len(dets)} ship candidates "
                f"(k={args.k})"
            )

            if dets:

                lon, lat = pixel_to_lonlat(
                    grid,
                    np.array([
                        d["row"] for d in dets
                    ]),
                    np.array([
                        d["col"] for d in dets
                    ]),
                )

                for d, x, y in zip(
                    dets,
                    lon,
                    lat,
                ):

                    d["lon"] = float(x)
                    d["lat"] = float(y)

                    # Heuristic score, NOT a calibrated probability.
                    d["conf"] = round(
                        float(
                            np.clip(
                                d["z"] / (2 * args.k),
                                0.5,
                                0.99,
                            )
                        ),
                        2,
                    )

                for d in sorted(
                    dets,
                    key=lambda d: -d["z"],
                )[:5]:

                    print(
                        f"  z={d['z']:.1f} "
                        f"area={d['area']}px "
                        f"lat={d['lat']:.5f} "
                        f"lon={d['lon']:.5f}"
                    )

            if args.export_csv:
                export_candidates_csv(
                    dets,
                    obs.observation_id,
                    args.pol,
                    args.export_csv,
                )

            sheet = save_sheet(
                src,
                dets,
                SHEET_PATH.format(
                    obs.observation_id
                ),
                start=args.sheet_from,
            )

            if sheet:
                print(
                    "Contact sheet:",
                    sheet,
                )

        if args.dry_run:
            print(
                "Dry run: database untouched."
            )
            return

        db.execute(
            sa.text(
                """
                DELETE FROM detections
                WHERE observation_id = :o
                  AND model IN (:m, :legacy)
                """
            ),
            {
                "o": obs.observation_id,
                "m": MODEL,
                "legacy": LEGACY_MODELS[0],
            },
        )

        if dets:

            db.execute(
                sa.text(
                    """
                    INSERT INTO detections
                        (observation_id, class_name,
                         confidence, location, model)
                    VALUES
                        (:o, 'ship', :c,
                         ST_SetSRID(
                             ST_MakePoint(:lon, :lat),
                             4326
                         ),
                         :m)
                    """
                ),
                [
                    {
                        "o": obs.observation_id,
                        "c": d["conf"],
                        "lon": d["lon"],
                        "lat": d["lat"],
                        "m": MODEL,
                    }
                    for d in dets
                ],
            )

        db.commit()

        print(
            f"Stored {len(dets)} ships "
            f"for observation {obs.observation_id}."
        )

    finally:
        db.close()


if __name__ == "__main__":
    main()
