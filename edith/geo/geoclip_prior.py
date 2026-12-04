"""Optional local prior from GeoCLIP (https://github.com/VicenteVivan/geo-clip).

Free and runs on your machine, but needs PyTorch and downloads model weights
on first use (pip install "edith[geoclip]", then EDITH_GEOCLIP=true). Its
guesses are often hundreds of km off, so the agent gets them only as a weak
hint. Not tested in the build environment (no PyTorch there).
"""

from __future__ import annotations

import logging
import os
import tempfile

log = logging.getLogger(__name__)
_MODEL = None


def predict(image_bytes: bytes, top_k: int = 5) -> list[dict]:
    global _MODEL
    try:
        from geoclip import GeoCLIP  # type: ignore
    except Exception:
        return []
    try:
        if _MODEL is None:
            _MODEL = GeoCLIP()
        fd, path = tempfile.mkstemp(suffix=".jpg")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(image_bytes)
            gps, probs = _MODEL.predict(path, top_k=top_k)
        finally:
            os.unlink(path)
        return [{"lat": round(float(g[0]), 4), "lon": round(float(g[1]), 4), "p": round(float(p), 4)}
                for g, p in zip(gps, probs)]
    except Exception as e:  # never let the optional prior break a run
        log.warning("GeoCLIP failed: %s", e)
        return []
