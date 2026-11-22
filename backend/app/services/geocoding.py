# app/services/geocoding.py
import time
import requests

NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"
_last_call_time = 0.0

def reverse_geocode(lat: float, lon: float) -> str | None:
    """Returns 'City, Country' in English for a coordinate, or None if lookup fails."""
    global _last_call_time
    elapsed = time.time() - _last_call_time
    if elapsed < 1.0:
        time.sleep(1.0 - elapsed)

    try:
        response = requests.get(
            NOMINATIM_URL,
            params={
                "lat": lat,
                "lon": lon,
                "format": "json",
                "zoom": 10,
                "accept-language": "en",
            },
            headers={"User-Agent": "sensor-fusion-app/1.0"},
            timeout=10,
        )
        response.raise_for_status()
        _last_call_time = time.time()
        address = response.json().get("address", {})
        place = (
            address.get("city") or address.get("town")
            or address.get("village") or address.get("county")
            or address.get("state")
        )
        country = address.get("country")
        return f"{place}, {country}" if place and country else response.json().get("display_name")
    except (requests.RequestException, ValueError):
        return None