import io
import math
import os
from datetime import datetime, timezone
from typing import cast
from xml.sax.saxutils import escape

import numpy as np
import requests
from geoalchemy2 import WKBElement
from geoalchemy2.shape import to_shape
from PIL import Image as PILImage, ImageColor, ImageDraw
from reportlab.graphics.shapes import Circle, Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image as RLImage,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from shapely.geometry import Polygon as ShapelyPolygon, box
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.detection import Detection
from app.models.observation import Observation, OpticalBand, UAVImage
from app.models.sensor import Sensor
from app.services.detection_crops import crop_detection
from app.services.detection_style import DEFAULT_MIN_CONF, color_for
from app.services.preview import PREVIEW_DIR, render_sentinel2_crop

GEOAI_URL = os.getenv("GEOAI_URL", "http://geoai_agent:8001")

# Same palette as the frontend (theme.js), keyed by sensor_type.
SENSOR_COLORS = {
    "optical_satellite": "#2196F3",
    "sar_satellite": "#9C27B0",
    "lidar": "#795548",
    "radar": "#F44336",
    "uav_optical": "#4CAF50",
}

SEVERITY_COLORS = {
    "high": "#E5484D",
    "medium": "#E8A33D",
    "low": "#8A94A6",
    "info": "#4CAF50",
}

CLASS_LABELS = {
    "vehicle": "vehicle (cars, trucks, trailers, carts, jet skis)",
}

CONTENT_W = A4[0] - 40 * mm
INK = "#1B212B"

TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
TILE_CACHE = os.path.join(os.path.dirname(PREVIEW_DIR), "tile_cache")
TILE = 256
USER_AGENT = "sensor-fusion-prototype/1.0 (area report generator)"


# ---------------------------------------------------------
# Data
# ---------------------------------------------------------

def _collect(db: Session, bbox) -> dict:
    envelope = func.ST_MakeEnvelope(*bbox, 4326)
    clip = box(*bbox)

    rows = (
        db.query(Observation, Sensor.name, Sensor.sensor_type)
        .join(Sensor, Observation.sensor_id == Sensor.sensor_id)
        .filter(func.ST_Intersects(Observation.footprint, envelope))
        # '#' marks the early/late demo copies of a flight: skip them.
        .filter(~Observation.file_path.contains("#"))
        .order_by(Sensor.sensor_id, Observation.acquired_at.desc())
        .all()
    )

    sensors: dict[str, dict] = {}
    optical = None  # (acquired_at, observation_id) of the newest Sentinel-2 scene

    for obs, name, sensor_type in rows:
        s = sensors.setdefault(
            name,
            {"type": sensor_type, "count": 0, "latest": None, "place": None,
             "resolution": None, "geoms": [], "full": False},
        )
        s["count"] += 1

        if s["latest"] is None or obs.acquired_at > s["latest"]:
            s["latest"] = obs.acquired_at
            s["place"] = obs.location_name

        if obs.resolution_m is not None:
            res = float(obs.resolution_m)
            s["resolution"] = res if s["resolution"] is None else min(s["resolution"], res)

        geom = to_shape(cast(WKBElement, obs.footprint)).intersection(clip)
        if not geom.is_empty:
            s["geoms"].append(geom)
            if geom.area >= 0.999 * clip.area:
                s["full"] = True  # covers the whole report area

        if sensor_type == "optical_satellite" and (
            optical is None or obs.acquired_at > optical[0]
        ):
            optical = (obs.acquired_at, obs.observation_id)

    det_rows = (
        db.query(
            Detection.class_name,
            Detection.confidence,
            func.ST_Y(Detection.location),
            func.ST_X(Detection.location),
        )
        .filter(func.ST_Intersects(Detection.location, envelope))
        .filter(Detection.confidence >= DEFAULT_MIN_CONF)
        .all()
    )

    by_class: dict[str, list[float]] = {}
    points = []
    for class_name, conf, lat, lon in det_rows:
        by_class.setdefault(class_name, []).append(float(conf))
        points.append((float(lat), float(lon), class_name))

    return {
        "sensors": sensors,
        "by_class": by_class,
        "points": points,
        "optical_id": optical[1] if optical else None,
    }


def _fetch_analysis(bbox) -> dict | None:
    """GeoAI analysis for the area; None if the service is unreachable."""
    try:
        resp = requests.get(
            f"{GEOAI_URL}/analyze",
            params={
                "min_lon": bbox.min_lon, "min_lat": bbox.min_lat,
                "max_lon": bbox.max_lon, "max_lat": bbox.max_lat,
            },
            timeout=8,
        )
        resp.raise_for_status()
        return resp.json()
    except Exception:
        return None


# ---------------------------------------------------------
# Basemaps (anything with .image, .to_px(lon, lat), .m_per_px, .attribution)
# ---------------------------------------------------------

class Basemap:
    def __init__(self, image, to_px, m_per_px, attribution=""):
        self.image = image
        self.to_px = to_px
        self.m_per_px = m_per_px
        self.attribution = attribution


def _mercator(lon: float, lat: float, z: int) -> tuple[float, float]:
    """Fractional slippy-map tile coordinates."""
    n = 2.0 ** z
    x = (lon + 180.0) / 360.0 * n
    y = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n
    return x, y


def _get_tile(z: int, x: int, y: int):
    path = os.path.join(TILE_CACHE, str(z), str(x), f"{y}.png")

    if os.path.isfile(path):
        return PILImage.open(path).convert("RGB")

    try:
        resp = requests.get(
            TILE_URL.format(z=z, x=x, y=y),
            headers={"User-Agent": USER_AGENT},
            timeout=6,
        )
        resp.raise_for_status()
    except Exception:
        return None

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(resp.content)

    return PILImage.open(io.BytesIO(resp.content)).convert("RGB")


def build_basemap(bbox, width_px: int = 1000, max_tiles: int = 36):
    """OpenStreetMap image of a lon/lat box; None if no tile could be fetched."""
    min_lon, min_lat, max_lon, max_lat = bbox

    # Highest zoom (sharpest) that stays within the tile budget.
    for z in range(19, 0, -1):
        fx0, fy1 = _mercator(min_lon, min_lat, z)
        fx1, fy0 = _mercator(max_lon, max_lat, z)
        tx0, tx1 = math.floor(fx0), math.floor(fx1)
        ty0, ty1 = math.floor(fy0), math.floor(fy1)
        if (tx1 - tx0 + 1) * (ty1 - ty0 + 1) <= max_tiles:
            break

    canvas = PILImage.new(
        "RGB", ((tx1 - tx0 + 1) * TILE, (ty1 - ty0 + 1) * TILE), (232, 236, 240)
    )

    loaded = 0
    for tx in range(tx0, tx1 + 1):
        for ty in range(ty0, ty1 + 1):
            tile = _get_tile(z, tx, ty)
            if tile is not None:
                canvas.paste(tile, ((tx - tx0) * TILE, (ty - ty0) * TILE))
                loaded += 1

    if loaded == 0:
        return None

    image = canvas.crop((
        round((fx0 - tx0) * TILE), round((fy0 - ty0) * TILE),
        round((fx1 - tx0) * TILE), round((fy1 - ty0) * TILE),
    ))

    scale = min(1.0, width_px / image.width)
    if scale < 1.0:
        image = image.resize(
            (round(image.width * scale), round(image.height * scale)),
            PILImage.LANCZOS,
        )

    def to_px(lon: float, lat: float) -> tuple[float, float]:
        fx, fy = _mercator(lon, lat, z)
        return (fx - fx0) * TILE * scale, (fy - fy0) * TILE * scale

    mid_lat = (min_lat + max_lat) / 2
    m_per_px = 156543.03392 * math.cos(math.radians(mid_lat)) / (2 ** z) / scale

    return Basemap(image, to_px, m_per_px, "Map data © OpenStreetMap contributors")


def _plain_base(bbox, width_px: int = 1000) -> Basemap:
    """Fallback when no imagery is available: a light background."""
    min_lon, min_lat, max_lon, max_lat = bbox
    mid = (min_lat + max_lat) / 2
    w_m = (max_lon - min_lon) * 111_320 * math.cos(math.radians(mid))
    h_m = (max_lat - min_lat) * 110_570
    height = max(1, round(width_px * h_m / w_m))

    def to_px(lon, lat):
        return (
            (lon - min_lon) / (max_lon - min_lon) * width_px,
            (max_lat - lat) / (max_lat - min_lat) * height,
        )

    return Basemap(PILImage.new("RGB", (width_px, height), (232, 236, 240)),
                   to_px, w_m / width_px)


def _optical_base(db: Session, bbox, observation_id: int, width_px: int = 1000):
    """Sentinel-2 true-colour image of the report area; None if unavailable."""
    bands = [
        {"band_name": b.band_name, "file_path": b.file_path}
        for b in db.query(OpticalBand).filter(OpticalBand.observation_id == observation_id)
    ]
    if not bands:
        return None

    try:
        png = render_sentinel2_crop(bands, tuple(bbox), max_size=width_px)
    except Exception:
        return None

    rgba = PILImage.open(io.BytesIO(png)).convert("RGBA")
    image = PILImage.new("RGB", rgba.size, (232, 236, 240))
    image.paste(rgba, mask=rgba.split()[3])

    min_lon, min_lat, max_lon, max_lat = bbox
    w, h = image.size
    mid = (min_lat + max_lat) / 2

    def to_px(lon, lat):
        return (
            (lon - min_lon) / (max_lon - min_lon) * w,
            (max_lat - lat) / (max_lat - min_lat) * h,
        )

    m_per_px = (max_lon - min_lon) * 111_320 * math.cos(math.radians(mid)) / w

    return Basemap(image, to_px, m_per_px, "Contains modified Copernicus Sentinel data")


# ---------------------------------------------------------
# Drawing helpers
# ---------------------------------------------------------

def _overlay(image, draw_fn, ss: int = 3):
    """Anti-aliased vector overlay: draw at ss x resolution, shrink, composite."""
    w, h = image.size
    layer = PILImage.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(layer), ss)
    layer = layer.resize((w, h), PILImage.LANCZOS)
    return PILImage.alpha_composite(image.convert("RGBA"), layer).convert("RGB")


def _outline(d, geom, to_px, rgb, width: float, s: int):
    for part in getattr(geom, "geoms", [geom]):
        if not isinstance(part, ShapelyPolygon) or part.is_empty:
            continue

        pts = [
            (x * s, y * s)
            for x, y in (to_px(lon, lat) for lon, lat in part.exterior.coords)
        ]
        d.line(pts, fill=(255, 255, 255, 255), width=int((width + 2) * s))
        d.line(pts, fill=(*rgb, 255), width=int(width * s))


def _density_layer(points, to_px, size, sigma_px: float):
    """Soft heat glow where detections cluster (RGBA, transparent elsewhere)."""
    w, h = size
    grid = np.zeros((h, w), dtype=np.float32)

    for lat, lon, _ in points:
        x, y = to_px(lon, lat)
        if 0 <= x < w and 0 <= y < h:
            grid[int(y), int(x)] += 1.0

    radius = max(1, min(int(3 * sigma_px), min(w, h) // 2 - 1))
    kernel = np.exp(-0.5 * (np.arange(-radius, radius + 1) / sigma_px) ** 2)
    kernel /= kernel.sum()

    for axis in (0, 1):
        grid = np.apply_along_axis(
            lambda m: np.convolve(m, kernel, mode="same"), axis, grid
        )

    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    peak = grid.max()

    if peak > 0:
        t = grid / peak
        rgba[..., 0] = 255
        rgba[..., 1] = (200 * (1 - t)).astype(np.uint8)
        rgba[..., 3] = (np.clip(t * 1.4, 0, 1) * 0.6 * 255 * (t > 0.04)).astype(np.uint8)

    return PILImage.fromarray(rgba)


def _flow_image(pil, max_w: float, max_h: float, align: str = "LEFT"):
    """PIL image -> reportlab flowable fitted into a box. Returns (flowable, points per px)."""
    buffer = io.BytesIO()
    pil.convert("RGB").save(buffer, format="JPEG", quality=90)
    buffer.seek(0)

    w, h = pil.size
    k = min(max_w / w, max_h / h)

    flowable = RLImage(buffer, width=w * k, height=h * k)
    flowable.hAlign = align
    return flowable, k


def _legend(items, width: float, bar=None) -> Drawing:
    """items: [(label, hex colour, 'dot' | 'line')]; bar: (label, length in points)."""
    per_row = 4
    rows = max(1, math.ceil(len(items) / per_row))
    height = 6 + 14 * rows + (16 if bar else 0)
    drawing = Drawing(width, height)
    col_w = width / per_row

    for i, (label, hex_color, shape) in enumerate(items):
        x = (i % per_row) * col_w
        y = height - 6 - 14 * (i // per_row + 1) + 3
        fill = colors.HexColor(hex_color)

        if shape == "dot":
            drawing.add(Circle(x + 5, y + 3, 3.5, fillColor=fill, strokeColor=None))
        else:
            drawing.add(Rect(x, y + 1, 10, 4, fillColor=fill, strokeColor=None))

        drawing.add(String(x + 14, y, label, fontSize=8, fillColor=colors.HexColor("#444444")))

    if bar:
        label, length = bar
        drawing.add(Line(0, 6, length, 6, strokeColor=colors.black, strokeWidth=1.5))
        drawing.add(String(length + 4, 3, label, fontSize=8))

    return drawing


# ---------------------------------------------------------
# Figures
# ---------------------------------------------------------

def _overview(db: Session, bbox, data: dict):
    """Satellite image of the report area with the narrower sensors outlined."""
    base = None
    if data["optical_id"] is not None:
        base = _optical_base(db, bbox, data["optical_id"])
    if base is None:
        base = build_basemap(tuple(bbox), width_px=1000)
    if base is None:
        return None

    narrow = {n: s for n, s in data["sensors"].items() if not s["full"] and s["geoms"]}
    full = [n for n, s in data["sensors"].items() if s["full"]]

    def draw(d, s):
        for sd in narrow.values():
            rgb = ImageColor.getrgb(SENSOR_COLORS.get(sd["type"], "#999999"))

            for geom in sd["geoms"]:
                _outline(d, geom, base.to_px, rgb, 3, s)

                minx, miny, maxx, maxy = geom.bounds
                x0, y0 = base.to_px(minx, maxy)
                x1, y1 = base.to_px(maxx, miny)

                if max(abs(x1 - x0), abs(y1 - y0)) < 40:  # tiny footprint: ring it
                    cx, cy, r = (x0 + x1) / 2, (y0 + y1) / 2, 22
                    box_ = [(cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s]
                    d.ellipse(box_, outline=(255, 255, 255, 255), width=int(6 * s))
                    d.ellipse(box_, outline=(*rgb, 255), width=int(3 * s))

    image, _ = _flow_image(_overlay(base.image, draw), CONTENT_W, 125 * mm)
    legend = _legend(
        [(n, SENSOR_COLORS.get(sd["type"], "#999999"), "line") for n, sd in narrow.items()],
        CONTENT_W,
    )

    caption = "Outlines: where the narrower sensors cover. "
    if full:
        caption += f"{', '.join(full)} cover the whole area. "
    caption += base.attribution + "."

    return image, legend, caption


def _detail_map(data: dict):
    """Zoomed map of the detected objects: heat glow plus one coloured dot per object."""
    points = data["points"]
    if not points:
        return None

    lats = [p[0] for p in points]
    lons = [p[1] for p in points]
    c_lat, c_lon = (min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2

    m_lat = 111_320.0
    m_lon = 111_320.0 * math.cos(math.radians(c_lat))

    # 20 % margin, at least 100 m across, and never extremely elongated.
    half_x = max((max(lons) - min(lons)) / 2 * m_lon * 1.2, 50.0)
    half_y = max((max(lats) - min(lats)) / 2 * m_lat * 1.2, 50.0)
    half_x, half_y = max(half_x, 0.6 * half_y), max(half_y, 0.6 * half_x)

    area = (
        c_lon - half_x / m_lon, c_lat - half_y / m_lat,
        c_lon + half_x / m_lon, c_lat + half_y / m_lat,
    )

    base = build_basemap(area, width_px=1100) or _plain_base(area)

    image = base.image.convert("RGBA")
    sigma = max(4.0, 6.0 / base.m_per_px)  # about 6 m
    image = PILImage.alpha_composite(
        image, _density_layer(points, base.to_px, image.size, sigma)
    )

    dot = max(4.0, image.width / 120)

    def draw(d, s):
        for sd in data["sensors"].values():
            if sd["type"] == "uav_optical":
                for geom in sd["geoms"]:
                    _outline(
                        d, geom, base.to_px,
                        ImageColor.getrgb(SENSOR_COLORS["uav_optical"]), 3, s,
                    )

        for lat, lon, cls in points:
            x, y = base.to_px(lon, lat)
            d.ellipse(
                [(x - dot) * s, (y - dot) * s, (x + dot) * s, (y + dot) * s],
                fill=(*ImageColor.getrgb(color_for(cls)), 255),
                outline=(255, 255, 255, 255),
                width=int(1.5 * s),
            )

    image, k = _flow_image(_overlay(image, draw), CONTENT_W, 150 * mm)

    # Scale bar: the largest round length that fits in a quarter of the width.
    pt_per_m = k / base.m_per_px
    bar_m = max(
        (m for m in (5, 10, 20, 50, 100, 200, 500) if m * pt_per_m <= CONTENT_W / 4),
        default=5,
    )

    items = [
        (f"{CLASS_LABELS.get(name, name).split(' (')[0]} ({len(confs)})",
         color_for(name), "dot")
        for name, confs in sorted(data["by_class"].items(), key=lambda kv: -len(kv[1]))
    ]
    items.append(("UAV flight area", SENSOR_COLORS["uav_optical"], "line"))

    legend = _legend(items, CONTENT_W, bar=(f"{bar_m} m", bar_m * pt_per_m))
    return image, legend, base.attribution


def _gallery(db: Session, bbox, class_order: list[str], styles: dict, per_class: int = 4):
    """Real photo crops of the most confident detections of each class."""
    envelope = func.ST_MakeEnvelope(*bbox, 4326)

    rows = (
        db.query(
            Detection.id,
            Detection.class_name,
            Detection.confidence,
            Detection.bbox_px,
            Detection.uav_image_id,
            UAVImage.filename,
            Observation.file_path,
        )
        .join(Observation, Detection.observation_id == Observation.observation_id)
        .join(UAVImage, Detection.uav_image_id == UAVImage.id)
        .filter(func.ST_Intersects(Detection.location, envelope))
        .filter(Detection.confidence >= DEFAULT_MIN_CONF)
        .order_by(Detection.confidence.desc())
        .all()
    )

    picks: dict[str, list] = {}
    for r in rows:
        chosen = picks.setdefault(r.class_name, [])
        # Different source photos, so the examples aren't near-duplicates.
        if len(chosen) < per_class and all(c.uav_image_id != r.uav_image_id for c in chosen):
            chosen.append(r)

    blocks = []
    for cls in class_order:
        cells = []
        for r in picks.get(cls, []):
            crop = crop_detection(r, 360)
            if crop is None:
                continue
            image, _ = _flow_image(crop, 38 * mm, 38 * mm, align="CENTER")
            cells.append([image, Paragraph(f"{r.class_name} - {r.confidence:.0%}", styles["cap"])])

        if not cells:
            continue

        cells += [""] * (4 - len(cells))
        table = Table([cells], colWidths=[CONTENT_W / 4] * 4)
        table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
        blocks.append(KeepTogether([Paragraph(CLASS_LABELS.get(cls, cls), styles["h3"]), table]))

    return blocks


# ---------------------------------------------------------
# PDF
# ---------------------------------------------------------

def _table(rows, widths, header_color=INK):
    table = Table(rows, colWidths=widths, repeatRows=1)
    table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(header_color)),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F2F4F7")]),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#C9CED6")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ])
    )
    return table


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.grey)
    canvas.drawString(20 * mm, 10 * mm, "Sensor Fusion Platform - area report")
    canvas.drawRightString(A4[0] - 20 * mm, 10 * mm, f"Page {doc.page}")
    canvas.restoreState()


def build_area_report(db: Session, bbox) -> bytes:
    data = _collect(db, bbox)
    analysis = _fetch_analysis(bbox)

    base_styles = getSampleStyleSheet()
    body = base_styles["BodyText"]
    styles = {
        "body": body,
        "h2": ParagraphStyle("h2", parent=base_styles["Heading2"],
                             textColor=colors.HexColor(INK), spaceBefore=10, spaceAfter=4),
        "h3": ParagraphStyle("h3", parent=body, fontName="Helvetica-Bold",
                             fontSize=10, spaceBefore=6, spaceAfter=2),
        "cell": ParagraphStyle("cell", parent=body, fontSize=9, leading=11),
        "small": ParagraphStyle("small", parent=body, fontSize=8, leading=10,
                                textColor=colors.HexColor("#6B7280")),
        "cap": ParagraphStyle("cap", parent=body, fontSize=8, leading=10,
                              alignment=1, textColor=colors.HexColor("#444444")),
    }
    cell, small = styles["cell"], styles["small"]

    sensors = data["sensors"]
    total_obs = sum(s["count"] for s in sensors.values())
    n_det = len(data["points"])

    mid_lat = (bbox.min_lat + bbox.max_lat) / 2
    w_km = (bbox.max_lon - bbox.min_lon) * 111.32 * math.cos(math.radians(mid_lat))
    h_km = (bbox.max_lat - bbox.min_lat) * 110.57

    # Header band
    title = Paragraph(
        '<font color="white" size="20"><b>Area report</b></font><br/>'
        f'<font color="#C9CED6" size="9">lon {bbox.min_lon:.4f} to {bbox.max_lon:.4f}, '
        f'lat {bbox.min_lat:.4f} to {bbox.max_lat:.4f} - generated '
        f'{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC</font>',
        ParagraphStyle("title", parent=body, leading=24),
    )
    header = Table([[title]], colWidths=[CONTENT_W])
    header.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(INK)),
        ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("TOPPADDING", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
    ]))

    # Summary tiles
    tile_style = ParagraphStyle("tile", parent=body, leading=20, alignment=1)
    tiles = [
        (total_obs, "observations"),
        (len(sensors), "sensors"),
        (n_det, "detected objects"),
        (f"{w_km * h_km:.0f} km²", "area"),
    ]
    kpis = Table(
        [[Paragraph(
            f'<font size="20" color="{INK}"><b>{value}</b></font><br/>'
            f'<font size="8" color="#6B7280">{label}</font>', tile_style)
          for value, label in tiles]],
        colWidths=[CONTENT_W / len(tiles)] * len(tiles),
    )
    kpis.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F2F4F7")),
        ("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#C9CED6")),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#C9CED6")),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))

    story = [header, Spacer(1, 8), kpis, Spacer(1, 6)]

    if total_obs == 0:
        story.append(Paragraph("No observations intersect this area.", body))
    else:
        story.append(Paragraph(
            f"{total_obs} observation(s) from {len(sensors)} sensor(s) cover this area; "
            f"{n_det} object(s) were detected. "
            + ("Multiple sensors overlap here, so multi-sensor fusion is possible."
               if len(sensors) > 1 else "Only one sensor covers this area."),
            body,
        ))

    if analysis and analysis.get("summary"):
        story.append(Paragraph(escape(analysis["summary"]), body))

    # Coverage table and overview
    if sensors:
        story += [Paragraph("Sensor coverage", styles["h2"])]
        rows = [["Sensor", "Obs.", "Latest", "Resolution", "Location"]]
        for name, s in sensors.items():
            rows.append([
                name,
                str(s["count"]),
                f"{s['latest']:%Y-%m-%d}",
                f"{s['resolution']:g} m" if s["resolution"] is not None else "-",
                Paragraph(escape(s["place"] or "-"), cell),
            ])
        story.append(_table(rows, [32 * mm, 14 * mm, 26 * mm, 24 * mm, 74 * mm]))

        overview = _overview(db, bbox, data)
        if overview:
            image, legend, caption = overview
            story.append(KeepTogether([
                Paragraph("Where the data is", styles["h2"]),
                image, legend, Paragraph(caption, small),
            ]))

    # Detections
    story.append(Paragraph("Detected objects", styles["h2"]))

    if data["by_class"]:
        order = [n for n, _ in sorted(data["by_class"].items(), key=lambda kv: -len(kv[1]))]

        detail = _detail_map(data)
        if detail:
            image, legend, attribution = detail
            story.append(KeepTogether([
                image, legend,
                Paragraph(
                    "One dot per object, with a glow where they cluster. "
                    f"Positions come from drone pose. {attribution}.", small),
            ]))

        story.append(Spacer(1, 6))
        rows = [["Class", "Count", "Avg. confidence"]]
        for name in order:
            confs = data["by_class"][name]
            rows.append([
                Paragraph(escape(CLASS_LABELS.get(name, name)), cell),
                str(len(confs)),
                f"{sum(confs) / len(confs):.2f}",
            ])
        story.append(_table(rows, [100 * mm, 30 * mm, 40 * mm]))

        notes = [
            "Positions are computed from drone pose (GPS, altitude, gimbal angles) "
            "and are accurate to a few metres. Only detections with at least "
            f"{DEFAULT_MIN_CONF:.0%} confidence are included.",
        ]
        if "vehicle" in data["by_class"]:
            notes.append(
                "'vehicle' covers cars, pickups, trailers, carts and watercraft: "
                "the classifier cannot reliably tell them apart at this resolution."
            )
        story += [Spacer(1, 4)] + [Paragraph(n, small) for n in notes]

        gallery = _gallery(db, bbox, order, styles)
        if gallery:
            story.append(Paragraph("Examples", styles["h2"]))
            story.append(Paragraph(
                "The most confident detection of each class, cropped from the source "
                "drone photos (yellow box = detected object).", small))
            story += gallery
    else:
        story.append(Paragraph("No detections in this area.", body))

    # GeoAI findings
    story.append(Paragraph("GeoAI findings", styles["h2"]))

    if analysis is None:
        story.append(Paragraph("GeoAI service unavailable - findings omitted.", body))
    elif not analysis.get("recommendations"):
        story.append(Paragraph("No issues flagged for this area.", body))
    else:
        rows = [["Severity", "Finding", "Details"]]
        style_cmds = []
        for i, rec in enumerate(analysis["recommendations"], start=1):
            sev = (rec.get("severity") or "info").lower()
            rows.append([
                sev.upper(),
                Paragraph(escape(rec.get("title", "")), cell),
                Paragraph(escape(rec.get("description", "")), cell),
            ])
            style_cmds.append(
                ("TEXTCOLOR", (0, i), (0, i), colors.HexColor(SEVERITY_COLORS.get(sev, "#8A94A6")))
            )
        table = _table(rows, [22 * mm, 48 * mm, 100 * mm])
        table.setStyle(TableStyle(style_cmds + [("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold")]))
        story.append(table)

    buffer = io.BytesIO()
    SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
        topMargin=18 * mm, bottomMargin=18 * mm, title="Area report",
    ).build(story, onFirstPage=_footer, onLaterPages=_footer)

    return buffer.getvalue()