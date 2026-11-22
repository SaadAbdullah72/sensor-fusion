import os
import re
import struct
from datetime import datetime, timezone
from typing import Optional

from app.ingestion.uav_images import UAVImageIngestor

_GPS_IFD = 0x8825
_EXIF_IFD = 0x8769
_XMP_BYTES = 128 * 1024  # DJI writes its XMP block near the file start


def _xmp_value(xmp: bytes, tag: str) -> Optional[float]:
    """Reads a numeric DJI XMP tag (attribute or element form)."""
    pattern = rb'%s\s*(?:="|>)\s*([-+]?\d+(?:\.\d+)?)' % re.escape(tag.encode())
    match = re.search(pattern, xmp)
    return float(match.group(1)) if match else None


def _dms_to_deg(dms, ref) -> float:
    if isinstance(ref, bytes):
        ref = ref.decode("ascii", errors="ignore").rstrip("\x00")
    deg = float(dms[0]) + float(dms[1]) / 60 + float(dms[2]) / 3600
    return -deg if ref in ("S", "W") else deg


def _read_exif(path: str):
    """Read the EXIF GPS and capture-time fields without an imaging dependency."""
    with open(path, "rb") as image:
        if image.read(2) != b"\xff\xd8":
            return {}, {}

        tiff = None
        while True:
            byte = image.read(1)
            if not byte:
                break
            if byte != b"\xff":
                continue
            marker = image.read(1)
            while marker == b"\xff":
                marker = image.read(1)
            if not marker or marker in (b"\xd9", b"\xda"):
                break
            if marker in (b"\x01",) or b"\xd0" <= marker <= b"\xd7":
                continue
            length_data = image.read(2)
            if len(length_data) != 2:
                break
            length = struct.unpack(">H", length_data)[0]
            segment = image.read(length - 2)
            if marker == b"\xe1" and segment.startswith(b"Exif\x00\x00"):
                tiff = segment[6:]
                break

    if not tiff or len(tiff) < 8:
        return {}, {}
    if tiff[:2] == b"II":
        endian = "<"
    elif tiff[:2] == b"MM":
        endian = ">"
    else:
        return {}, {}

    def read_ifd(offset):
        if offset < 0 or offset + 2 > len(tiff):
            return {}
        count = struct.unpack_from(endian + "H", tiff, offset)[0]
        result = {}
        sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}
        for index in range(count):
            entry = offset + 2 + index * 12
            if entry + 12 > len(tiff):
                break
            tag, kind, value_count = struct.unpack_from(endian + "HHI", tiff, entry)
            size = sizes.get(kind)
            if size is None:
                continue
            byte_count = size * value_count
            value_offset = entry + 8 if byte_count <= 4 else struct.unpack_from(
                endian + "I", tiff, entry + 8
            )[0]
            if value_offset + byte_count > len(tiff):
                continue
            raw = tiff[value_offset:value_offset + byte_count]
            if kind == 2:
                value = raw.rstrip(b"\x00").decode("ascii", errors="replace")
            elif kind == 7:
                value = raw
            else:
                formats = {1: "B", 3: "H", 4: "I", 5: "II", 9: "i", 10: "ii"}
                fmt = formats[kind]
                values = []
                for item in range(value_count):
                    parts = struct.unpack_from(endian + fmt, raw, item * size)
                    if kind in (5, 10):
                        values.append(parts[0] / parts[1] if parts[1] else 0.0)
                    else:
                        values.append(parts[0])
                value = values[0] if value_count == 1 else values
            result[tag] = value
        return result

    ifd0 = read_ifd(struct.unpack_from(endian + "I", tiff, 4)[0])
    gps = read_ifd(ifd0.get(0x8825, 0))
    exif = read_ifd(ifd0.get(0x8769, 0))
    return gps, {**ifd0, **exif}


def _read_image(path: str) -> Optional[dict]:
    gps, exif = _read_exif(path)
    taken = exif.get(0x9003) or exif.get(0x0132)

    if not gps or 2 not in gps or 4 not in gps:
        return None  # no GPS fix: cannot be georeferenced

    with open(path, "rb") as f:
        xmp = f.read(_XMP_BYTES)

    # Height above takeoff point; the EXIF altitude tag is unreliable on DJI.
    altitude = _xmp_value(xmp, "RelativeAltitude")
    if altitude is None:
        altitude = float(gps.get(6, 0))
        if gps.get(5) in (1, b"\x01"):
            altitude = -altitude

    try:
        captured_at = datetime.strptime(str(taken), "%Y:%m:%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
    except (TypeError, ValueError):
        captured_at = datetime.fromtimestamp(os.path.getmtime(path), tz=timezone.utc)

    return {
        "filename": os.path.basename(path),
        "latitude": _dms_to_deg(gps[2], gps.get(1)),
        "longitude": _dms_to_deg(gps[4], gps.get(3)),
        "altitude_m": altitude,
        "omega_deg": _xmp_value(xmp, "GimbalRollDegree"),   # roll
        "kappa_deg": _xmp_value(xmp, "GimbalYawDegree"),    # yaw
        "phi1_deg": _xmp_value(xmp, "GimbalPitchDegree"),   # pitch (-90 = straight down)
        "phi2_deg": None,
        "captured_at": captured_at,
    }


class ExifUAVIngestor(UAVImageIngestor):
    """Ingests a folder of geotagged drone JPEGs (EXIF GPS + DJI XMP)."""

    def parse(self, source_path: str):
        parsed = []

        for name in sorted(os.listdir(source_path)):
            if not name.lower().endswith((".jpg", ".jpeg")):
                continue

            record = _read_image(os.path.join(source_path, name))
            if record:
                parsed.append(record)

        if not parsed:
            raise ValueError(f"No geotagged JPEGs found in {source_path}")

        return parsed