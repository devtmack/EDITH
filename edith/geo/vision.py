"""Google Cloud Vision (paid, optional): landmarks, logos, text and web matches.

Off unless GOOGLE_VISION_API_KEY is set. When on, the photo itself is sent to
Google. Web detection (EDITH_GEO_VISION_WEB, default on) also asks Google for
pages that show the same or similar pictures, which is a reverse image search.
"""

from __future__ import annotations

import base64

import httpx

from .config import GeoSettings

API = "https://vision.googleapis.com/v1/images:annotate"


def annotate(image_bytes: bytes, geo: GeoSettings, client: httpx.Client | None = None) -> dict:
    if not geo.google_vision_key:
        return {"error": "Google Vision is off (no GOOGLE_VISION_API_KEY)"}
    features = [
        {"type": "LANDMARK_DETECTION", "maxResults": 5},
        {"type": "LOGO_DETECTION", "maxResults": 5},
        {"type": "TEXT_DETECTION", "maxResults": 1},
    ]
    if geo.google_vision_web:
        features.append({"type": "WEB_DETECTION", "maxResults": 10})
    body = {"requests": [{"image": {"content": base64.b64encode(image_bytes).decode()}, "features": features}]}
    c = client or httpx.Client(timeout=60)
    r = c.post(API, params={"key": geo.google_vision_key}, json=body)
    r.raise_for_status()
    res = (r.json().get("responses") or [{}])[0]
    if res.get("error"):
        return {"error": res["error"].get("message", "Vision error")}
    out: dict = {"landmarks": [], "logos": [], "text": "", "web": {}}
    for lm in res.get("landmarkAnnotations", []):
        locs = [loc.get("latLng", {}) for loc in lm.get("locations", [])]
        ll = locs[0] if locs else {}
        out["landmarks"].append({"name": lm.get("description", ""), "score": round(lm.get("score", 0), 3),
                                 "lat": ll.get("latitude"), "lon": ll.get("longitude")})
    out["logos"] = [{"name": g.get("description", ""), "score": round(g.get("score", 0), 3)}
                    for g in res.get("logoAnnotations", [])]
    texts = res.get("textAnnotations") or []
    if texts:
        out["text"] = texts[0].get("description", "")[:2000]
        locale = texts[0].get("locale")
        if locale:
            out["text_language"] = locale
    web = res.get("webDetection") or {}
    if web:
        out["web"] = {
            "best_guess": [b.get("label") for b in web.get("bestGuessLabels", [])],
            "entities": [{"name": e.get("description"), "score": round(e.get("score", 0), 2)}
                         for e in web.get("webEntities", []) if e.get("description")][:10],
            "pages": [{"title": p.get("pageTitle", "")[:150], "url": p.get("url")}
                      for p in web.get("pagesWithMatchingImages", [])][:8],
        }
    return out
