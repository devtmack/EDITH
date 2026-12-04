"""Street-level imagery to compare against the photo.

Google Street View Static API (paid, GOOGLE_MAPS_API_KEY) and Mapillary
(free token, MAPILLARY_TOKEN). Both are off without their key. Only
coordinates are sent, never the photo.
"""

from __future__ import annotations

import httpx

from .config import GeoSettings

SV = "https://maps.googleapis.com/maps/api/streetview"
MAPILLARY = "https://graph.mapillary.com/images"


def street_view(lat: float, lon: float, geo: GeoSettings, heading: float | None = None, fov: int = 90,
                pitch: int = 0, radius_m: int = 100, client: httpx.Client | None = None) -> dict:
    """Returns {"meta": {...}, "image": jpeg bytes or None}."""
    if not geo.google_maps_key:
        return {"error": "Street View is off (no GOOGLE_MAPS_API_KEY)"}
    c = client or httpx.Client(timeout=30)
    loc = f"{lat:.6f},{lon:.6f}"
    r = c.get(f"{SV}/metadata", params={"location": loc, "radius": radius_m, "source": "outdoor",
                                         "key": geo.google_maps_key})
    r.raise_for_status()
    meta = r.json()
    if meta.get("status") != "OK":
        return {"error": f"No Street View near there ({meta.get('status')})"}
    params = {"size": "640x640", "pano": meta.get("pano_id"), "fov": max(10, min(fov, 120)),
              "pitch": max(-90, min(pitch, 90)), "key": geo.google_maps_key}
    if heading is not None:
        params["heading"] = heading % 360
    img = c.get(SV, params=params)
    img.raise_for_status()
    loc_ = meta.get("location", {})
    return {"meta": {"lat": loc_.get("lat"), "lon": loc_.get("lng"), "date": meta.get("date"),
                     "heading": params.get("heading")}, "image": img.content}


def mapillary_nearby(lat: float, lon: float, geo: GeoSettings, radius_m: int = 150, limit: int = 3,
                     client: httpx.Client | None = None) -> dict:
    """Returns {"images": [{"lat","lon","captured_at","compass","image": bytes}]}."""
    if not geo.mapillary_token:
        return {"error": "Mapillary is off (no MAPILLARY_TOKEN)"}
    d = max(20, min(radius_m, 2000)) / 111_000
    bbox = f"{lon - d:.6f},{lat - d:.6f},{lon + d:.6f},{lat + d:.6f}"
    c = client or httpx.Client(timeout=30)
    r = c.get(MAPILLARY, params={"access_token": geo.mapillary_token, "bbox": bbox, "limit": max(1, min(limit, 5)),
                                 "fields": "id,computed_geometry,captured_at,compass_angle,thumb_1024_url"})
    r.raise_for_status()
    out = []
    for im in r.json().get("data", [])[:limit]:
        coords = (im.get("computed_geometry") or {}).get("coordinates") or [None, None]
        entry = {"lat": coords[1], "lon": coords[0], "captured_at": im.get("captured_at"),
                 "compass": im.get("compass_angle"), "image": None}
        url = im.get("thumb_1024_url")
        if url and url.startswith("https://"):
            try:
                t = c.get(url)
                t.raise_for_status()
                entry["image"] = t.content
            except httpx.HTTPError:
                pass
        out.append(entry)
    if not out:
        return {"error": "No Mapillary images near there"}
    return {"images": out}
