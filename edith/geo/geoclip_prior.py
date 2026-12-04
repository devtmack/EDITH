"""Local photo geolocation with GeoCLIP (https://github.com/VicenteVivan/geo-clip, MIT licence).

Free, runs on your machine, and sends the photo nowhere. It needs PyTorch
(pip install "edith[geoclip]"); on first use it downloads its weights and a
CLIP backbone from Hugging Face. It is on by default (EDITH_GEOCLIP=true) but
does nothing until the package is installed.

GeoCLIP only knows what places look like in general. It reads no text and does
no map checks, so its guesses are often tens to hundreds of km off. With Claude
or Gemini on, its points go to that model as a weak hint. On its own, its
candidates are shown as region-level guesses capped at low or medium confidence.
Not run in the build environment (no PyTorch there); the wrapper is tested with
a stand-in model.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import tempfile
import threading
from typing import Any

from .geomath import haversine_km, tier_for_radius
from .scoring import Candidate, calibrate

log = logging.getLogger(__name__)
_MODEL = None
_LOCK = threading.Lock()

CLUSTER_KM = 100  # points closer than this are one candidate
RADIUS_M = 150_000  # GeoCLIP is a region-level guess, not a street-level one
MAX_STATED = 0.5


def installed() -> bool:
    return importlib.util.find_spec("geoclip") is not None


def _model():
    global _MODEL
    with _LOCK:  # a preload thread and a first photo can race to load it
        if _MODEL is None:
            from geoclip import GeoCLIP  # type: ignore

            _MODEL = GeoCLIP()
    return _MODEL


def preload() -> bool:
    """Load the model now instead of on the first photo (EDITH_GEOCLIP_PRELOAD=true).

    The first photo is then fast, and the model stays in memory. On an Oracle Always
    Free A1 server that also keeps memory use up, one of the three things Oracle
    looks at before it reclaims an idle server (see docs/DEPLOY.md).
    """
    if not installed():
        return False
    try:
        _model()
        log.info("GeoCLIP loaded")
        return True
    except Exception as e:
        log.warning("GeoCLIP preload failed: %s", e)
        return False


def predict(image_bytes: bytes, top_k: int = 10, model: Any = None) -> list[dict]:
    """Top points as [{"lat", "lon", "p"}], or [] if GeoCLIP isn't installed or fails."""
    if model is None and not installed():
        return []
    try:
        m = model or _model()
        fd, path = tempfile.mkstemp(suffix=".jpg")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(image_bytes)
            gps, probs = m.predict(path, top_k=top_k)
        finally:
            os.unlink(path)
        return [{"lat": round(float(g[0]), 4), "lon": round(float(g[1]), 4), "p": round(float(p), 4)}
                for g, p in zip(gps, probs)]
    except Exception as e:  # never let the optional model break a run
        log.warning("GeoCLIP failed: %s", e)
        return []


def candidates(points: list[dict], od=None, max_out: int = 3) -> list[Candidate]:
    """Group nearby points and turn them into region-level candidates.

    `od` (an OpenData) is used only to put a place name on each one, best effort.
    The name lookup is not counted as a check, so the cap for no checks applies.
    """
    groups: list[dict] = []
    for pt in sorted(points, key=lambda x: -x["p"]):
        for g in groups:
            if haversine_km(g["lat"], g["lon"], pt["lat"], pt["lon"]) <= CLUSTER_KM:
                g["p"] += pt["p"]
                g["n"] += 1
                break
        else:
            groups.append({**pt, "n": 1})
    groups.sort(key=lambda g: -g["p"])
    out: list[Candidate] = []
    for g in groups[:max_out]:
        place = ""
        if od is not None:
            try:
                place = (od.reverse(g["lat"], g["lon"], zoom=8) or {}).get("name", "")
            except Exception:
                place = ""
        conf = round(min(MAX_STATED, g["p"]), 2)
        c = Candidate(lat=g["lat"], lon=g["lon"], radius_m=RADIUS_M, confidence=conf, stated_confidence=conf,
                      place=str(place)[:200], source="geoclip",
                      reasoning="GeoCLIP, a local model trained on geotagged photos, rates this region as a likely "
                                "match for how the scene looks. It reads no text and makes no map checks.",
                      evidence=[f"{g['n']} of GeoCLIP's top points fall here (summed probability {g['p']:.2f})"])
        c = calibrate(c, [])
        c.tier = tier_for_radius(RADIUS_M)
        out.append(c)
    return out
