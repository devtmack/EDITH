"""Small geo helpers: distance, accuracy tiers, and the sun's position (NOAA algorithm)."""

from __future__ import annotations

import math
from datetime import datetime, timezone

EARTH_KM = 6371.0088

# Standard image-geolocation accuracy bands (im2gps): street, city, region, country, continent.
BANDS_KM = (("street", 1), ("city", 25), ("region", 200), ("country", 750), ("continent", 2500))


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_KM * math.asin(min(1.0, math.sqrt(a)))


def tier_for_radius(radius_m: float) -> str:
    """How precise a candidate claims to be."""
    if radius_m <= 100:
        return "exact"
    km = radius_m / 1000
    for name, limit in BANDS_KM:
        if km <= limit:
            return name
    return "continent"


def valid_coords(lat, lon) -> bool:
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    if math.isnan(lat) or math.isnan(lon):
        return False
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return False
    return not (abs(lat) < 1e-6 and abs(lon) < 1e-6)  # "Null Island": an unset GPS fix


def sun_position(lat: float, lon: float, when: datetime) -> dict:
    """Solar azimuth (degrees clockwise from true north) and elevation for a UTC moment.

    NOAA general solar position equations; good to well under a degree, which is
    plenty for checking shadows in a photo.
    """
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    when = when.astimezone(timezone.utc)
    day = when.timetuple().tm_yday
    hour = when.hour + when.minute / 60 + when.second / 3600
    leap = when.year % 4 == 0 and (when.year % 100 != 0 or when.year % 400 == 0)
    g = 2 * math.pi / (366 if leap else 365) * (day - 1 + (hour - 12) / 24)
    eqtime = 229.18 * (
        0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
        - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g)
    )
    decl = (
        0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
        - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
        - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g)
    )
    tst = hour * 60 + eqtime + 4 * lon  # true solar time, minutes
    ha = math.radians(tst / 4 - 180)
    phi = math.radians(lat)
    cos_zen = math.sin(phi) * math.sin(decl) + math.cos(phi) * math.cos(decl) * math.cos(ha)
    zen = math.acos(max(-1.0, min(1.0, cos_zen)))
    elevation = 90 - math.degrees(zen)
    az = math.degrees(math.atan2(
        math.sin(ha), math.cos(ha) * math.sin(phi) - math.tan(decl) * math.cos(phi)
    )) + 180
    az %= 360
    shadow = (az + 180) % 360
    return {
        "azimuth_deg": round(az, 1),
        "elevation_deg": round(elevation, 1),
        "shadow_direction_deg": round(shadow, 1),
        "shadow_length_ratio": round(1 / math.tan(math.radians(elevation)), 2) if elevation > 0.5 else None,
        "sun_up": elevation > -0.833,
        "solar_noon_offset_min": round(720 - 4 * lon - eqtime - hour * 60, 0),
    }


def compass(deg: float) -> str:
    pts = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    return pts[int((deg % 360) / 22.5 + 0.5) % 16]
