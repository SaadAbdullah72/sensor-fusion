import glob
import io
import os

import numpy as np
import rasterio
from PIL import Image, ImageDraw
from rasterio.windows import Window
from scipy.interpolate import LinearNDInterpolator

CELL = 300          # output size in pixels
AZ_M = 10.1         # approximate ground spacing of Sentinel-1 GRDH (display only)
RG_M = 10.0


def _pixel_of(src, lon, lat):
    gcps, _ = src.gcps
    if not gcps:
        raise ValueError("The scene file has no GCPs")

    pts = np.array([[g.x, g.y] for g in gcps])
    rows = np.array([g.row for g in gcps], dtype=float)
    cols = np.array([g.col for g in gcps], dtype=float)

    r = float(np.asarray(LinearNDInterpolator(pts, rows)(lon, lat)).item())
    c = float(np.asarray(LinearNDInterpolator(pts, cols)(lon, lat)).item())

    if not (np.isfinite(r) and np.isfinite(c)):
        raise ValueError("Position is outside the scene")

    return r, c


def render_chip(scene_path, lon, lat, half_m=500.0):
    """PNG of the VV amplitude around a detection (radar geometry, not north-up)."""
    files = glob.glob(os.path.join(scene_path, "measurement", "*-vv-*.tiff")) or glob.glob(
        os.path.join(scene_path, "measurement", "*.tiff")
    )
    if not files:
        raise FileNotFoundError("Scene measurement file not found on disk")

    with rasterio.open(files[0]) as src:
        r, c = _pixel_of(src, lon, lat)
        h_az, h_rg = int(half_m / AZ_M), int(half_m / RG_M)

        a = src.read(
            1,
            window=Window(int(round(c)) - h_rg, int(round(r)) - h_az, 2 * h_rg, 2 * h_az),
            boundless=True,
            fill_value=0,
        ).astype(np.float32)

    ok = a > 0
    db = 20 * np.log10(np.maximum(a, 1))
    lo, hi = np.percentile(db[ok], [5, 99.9]) if ok.any() else (0.0, 1.0)

    img = (
        Image.fromarray(
            (np.clip((db - lo) / (hi - lo + 1e-6), 0, 1) * 255).astype(np.uint8)
        )
        .resize((CELL, CELL), Image.NEAREST)
        .convert("RGB")
    )

    m, rad = CELL // 2, 30
    ImageDraw.Draw(img).ellipse(
        (m - rad, m - rad, m + rad, m + rad), outline=(255, 235, 59), width=2
    )

    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    return buffer.getvalue()