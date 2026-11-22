import re
from typing import Optional

_COORD_PAIR = re.compile(r'(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)')


def parse_wkt_centroid(wkt: Optional[str]) -> Optional[dict]:
    if not wkt or not isinstance(wkt, str):
        return None

    pairs = _COORD_PAIR.findall(wkt)
    if not pairs:
        return None

    try:
        lons = [float(p[0]) for p in pairs]
        lats = [float(p[1]) for p in pairs]
    except ValueError:
        return None

    return {
        "lat": (min(lats) + max(lats)) / 2,
        "lon": (min(lons) + max(lons)) / 2,
    }