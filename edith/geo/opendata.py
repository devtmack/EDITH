"""Free map data: Nominatim (OpenStreetMap search) and Overpass (OSM queries).

Nominatim's usage policy: at most one request per second and an identifying
User-Agent. The User-Agent here is generic and never holds personal details;
set EDITH_CONTACT if you want to add a contact URL. Point EDITH_NOMINATIM_URL
or EDITH_OVERPASS_URL at your own instance for heavy use.
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

import httpx

from .config import GeoSettings

_NOMINATIM_LOCK = threading.Lock()
_last_nominatim = 0.0
_CACHE: dict[str, Any] = {}
_CACHE_MAX = 500


def _cached(key: str, fn):
    if key in _CACHE:
        return _CACHE[key]
    val = fn()
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = val
    return val


def _slim_place(p: dict) -> dict:
    out = {
        "name": p.get("display_name", ""),
        "lat": float(p["lat"]) if p.get("lat") else None,
        "lon": float(p["lon"]) if p.get("lon") else None,
        "type": f"{p.get('class', p.get('category', ''))}/{p.get('type', '')}",
    }
    if p.get("boundingbox"):
        out["bbox"] = [float(x) for x in p["boundingbox"]]
    if p.get("address"):
        out["address"] = {k: v for k, v in p["address"].items() if k not in ("ISO3166-2-lvl4", "ISO3166-2-lvl6")}
    return out


class OpenData:
    def __init__(self, geo: GeoSettings, client: httpx.Client | None = None, proxy: str | None = None):
        self.geo = geo
        self.client = client or httpx.Client(
            timeout=30, follow_redirects=True, proxy=proxy, headers={"User-Agent": geo.user_agent}
        )
        self.calls = 0

    # --- Nominatim -----------------------------------------------------------
    def _nominatim(self, path: str, params: dict) -> Any:
        global _last_nominatim
        params = {**params, "format": "jsonv2"}
        key = path + json.dumps(params, sort_keys=True)

        def fetch():
            global _last_nominatim
            with _NOMINATIM_LOCK:
                wait = 1.05 - (time.monotonic() - _last_nominatim)
                if wait > 0:
                    time.sleep(wait)
                _last_nominatim = time.monotonic()
                self.calls += 1
                r = self.client.get(self.geo.nominatim_url.rstrip("/") + path, params=params)
            r.raise_for_status()
            return r.json()

        return _cached(key, fetch)

    def geocode(self, query: str, country_codes: str = "", limit: int = 5) -> list[dict]:
        params: dict[str, Any] = {"q": query[:200], "limit": max(1, min(limit, 10)), "addressdetails": 1}
        if country_codes:
            params["countrycodes"] = re.sub(r"[^a-z,]", "", country_codes.lower())[:60]
        return [_slim_place(p) for p in self._nominatim("/search", params) or []]

    def reverse(self, lat: float, lon: float, zoom: int = 18) -> dict:
        data = self._nominatim("/reverse", {"lat": f"{lat:.6f}", "lon": f"{lon:.6f}", "zoom": zoom, "addressdetails": 1})
        if not data or "error" in data:
            return {"error": (data or {}).get("error", "nothing found")}
        return _slim_place(data)

    # --- Overpass ------------------------------------------------------------
    def overpass(self, query: str, max_elements: int = 60) -> dict:
        """Run an Overpass QL query. JSON output and a timeout are forced."""
        q = query.strip()
        q = re.sub(r"^\s*\[out:[a-z]+\]\s*;?", "", q)
        q = re.sub(r"^\s*\[timeout:\d+\]\s*;?", "", q)
        q = "[out:json][timeout:60];\n" + q
        if not re.search(r"\bout\b[^;]*;\s*$", q):
            q += "\nout center 200;"

        def fetch():
            self.calls += 1
            r = self.client.post(self.geo.overpass_url, data={"data": q}, timeout=90)
            r.raise_for_status()
            return r.json()

        data = _cached("ovp:" + q, fetch)
        els = data.get("elements", [])
        out = []
        for el in els[:max_elements]:
            c = el.get("center") or {}
            lat, lon = el.get("lat", c.get("lat")), el.get("lon", c.get("lon"))
            tags = el.get("tags", {})
            keep = {k: v for k, v in tags.items() if not k.startswith(("source", "note", "fixme"))}
            out.append({"type": el.get("type"), "id": el.get("id"), "lat": lat, "lon": lon,
                        "tags": dict(list(keep.items())[:15])})
        return {"count": len(els), "shown": len(out), "elements": out,
                **({"remark": data["remark"]} if data.get("remark") else {})}

    def search_names(self, name: str, bbox: list[float] | None = None, key: str = "name",
                     exact: bool = False, max_elements: int = 40) -> dict:
        """Find OSM features whose name (or another tag) matches text, optionally inside a bbox
        [south, west, north, east]. Without a bbox this can be slow; give one when you can."""
        clean = name.replace("\\", "").replace('"', "").strip()[:120]
        tag = re.sub(r"[^a-zA-Z0-9:_]", "", key) or "name"
        if exact:
            flt = f'["{tag}"="{clean}"]'
        else:
            flt = f'["{tag}"~"{re.escape(clean)}",i]'
        area = ""
        if bbox and len(bbox) == 4:
            s, w, n, e = (float(x) for x in bbox)
            area = f"({s:.5f},{w:.5f},{n:.5f},{e:.5f})"
        q = f"nwr{flt}{area};\nout center 200;"
        return self.overpass(q, max_elements=max_elements)
