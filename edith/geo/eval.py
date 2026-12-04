"""Measure accuracy on photos with known locations.

    python -m edith.geo.eval manifest.csv [--strip-gps] [--yes] [--out results.csv]

manifest.csv has columns: path,lat,lon (paths relative to the manifest).
--strip-gps re-encodes each photo without metadata first, so the agent has
to work from the pixels. With the agent on, every photo is a paid API run,
so --yes is required.

Reports the share of photos whose best candidate is within 1, 25, 200, 750
and 2500 km (the usual street / city / region / country / continent bands).
"""

from __future__ import annotations

import argparse
import csv
import io
import statistics
import sys
from pathlib import Path

from ..config import _load_dotenv
from .config import GeoSettings
from .geomath import BANDS_KM, haversine_km
from .metadata import open_oriented
from .pipeline import analyse


def strip(data: bytes) -> bytes:
    img = open_oriented(data).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=92)  # no exif= argument: metadata is dropped
    return buf.getvalue()


def summarise(dists: list[float | None]) -> dict:
    n = len(dists)
    found = [d for d in dists if d is not None]
    out = {"photos": n, "answered": len(found)}
    for name, km in BANDS_KM:
        out[f"{name} (<= {km} km)"] = f"{sum(1 for d in found if d <= km)}/{n}"
    if found:
        out["median km"] = round(statistics.median(found), 1)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m edith.geo.eval")
    ap.add_argument("manifest")
    ap.add_argument("--strip-gps", action="store_true")
    ap.add_argument("--yes", action="store_true", help="Confirm paid agent runs")
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    _load_dotenv(Path(".env"))
    geo = GeoSettings.from_env()
    if geo.reasoner and not a.yes:
        print(f"{geo.reasoner.title()} is on, so each photo is an API run (paid, or on Gemini's free tier sent to "
              "Google). Re-run with --yes to go ahead.")
        return 2
    base = Path(a.manifest).parent
    rows = list(csv.DictReader(open(a.manifest, newline="", encoding="utf-8")))
    dists: list[float | None] = []
    results = []
    for r in rows:
        data = (base / r["path"]).read_bytes()
        if a.strip_gps:
            data = strip(data)
        rep = analyse(data, Path(r["path"]).name, geo, run_agent=True)
        top = rep["candidates"][0] if rep["candidates"] else None
        d = haversine_km(float(r["lat"]), float(r["lon"]), top["lat"], top["lon"]) if top else None
        dists.append(d)
        results.append({"path": r["path"], "km": "" if d is None else round(d, 2),
                        "confidence": top["confidence"] if top else "", "place": top["place"] if top else ""})
        print(f"{r['path']}: {'no answer' if d is None else f'{d:.1f} km'}", flush=True)
    for k, v in summarise(dists).items():
        print(f"{k}: {v}")
    if a.out:
        with open(a.out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["path", "km", "confidence", "place"])
            w.writeheader()
            w.writerows(results)
    return 0


if __name__ == "__main__":
    sys.exit(main())
