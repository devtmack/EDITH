"""Photo geolocation from what the picture shows.

Runs whichever backends are set up: GeoCLIP (free, local, once installed), Claude
(ANTHROPIC_API_KEY) or Gemini (GEMINI_API_KEY) to read clues and check them against
OpenStreetMap, and Google Vision landmarks (GOOGLE_VISION_API_KEY).
"""

from __future__ import annotations

from ..geo import geoclip_prior, storage
from ..geo.config import GeoSettings
from ..geo.pipeline import EXIF_SOURCES, LABELS, analyse
from . import Finding, Module, ModuleResult
from .image_metadata import osm_url


def gmaps_url(lat: float, lon: float) -> str:
    return f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lon:.6f}"


class ImageGeolocateModule(Module):
    name = "image_geolocate"
    label = "Photo geolocation (visual clues + OSM)"
    kinds = ("image",)
    description = "Reads the photo for clues (GeoCLIP, Claude or Gemini) and checks them against OpenStreetMap."

    def __init__(self, geo: GeoSettings | None = None, client=None, od=None, http=None):
        self._geo, self.client, self.od, self.http = geo, client, od, http

    def geo(self) -> GeoSettings:
        return self._geo or GeoSettings.from_env()

    def enabled(self, settings):
        g = self.geo()
        if g.reasoner or g.google_vision_key or (g.geoclip and geoclip_prior.installed()):
            return True, ""
        return False, ('Off: install GeoCLIP (pip install "edith[geoclip]") for free local guesses, '
                       "or set ANTHROPIC_API_KEY or GEMINI_API_KEY")

    def run(self, query, settings) -> ModuleResult:
        g = self.geo()
        data, side = storage.load(settings.db_path, query)
        rep = analyse(data, side.get("filename", ""), g, note=side.get("note", ""), client=self.client,
                      proxy=settings.proxy, od=self.od, http=self.http)
        findings: list[Finding] = []
        agent = rep.get("agent") or {}
        cands = [c for c in rep["candidates"] if c["source"] not in EXIF_SOURCES]
        for i, c in enumerate(cands, 1):
            findings.append(Finding(
                site=f"#{i} {c['place'] or 'Candidate'}", url=osm_url(c["lat"], c["lon"]),
                confidence=c["label"],
                summary=f"{c['lat']:.5f}, {c['lon']:.5f} · within ~{_radius(c['radius_m'])} · "
                        f"confidence {c['confidence']:.2f}",
                data={"kind": "geo_candidate", **c, "gmaps": gmaps_url(c["lat"], c["lon"]),
                      "locations": [c["place"]] if c["place"] else []}))
        used = [LABELS[b] for b in rep.get("backends", []) if b in LABELS]
        if agent or rep.get("vision") or rep.get("geoclip") or rep.get("skipped"):
            default = ("GeoCLIP only: region-level guesses from how the scene looks" if rep.get("geoclip")
                       else "Google Vision only" if rep.get("vision") else "No visual model ran")
            findings.append(Finding(
                site="How it was worked out", confidence="low" if agent.get("error") else "medium",
                summary=agent.get("summary") or agent.get("error") or default,
                data={"kind": "geo_agent", "agent": agent, "vision": rep.get("vision"),
                      "geoclip": rep.get("geoclip"), "used": used, "skipped": rep.get("skipped", [])}))
        if cands:
            top = cands[0]
            msg = f"Best guess: {top['place'] or 'see map'} ({top['label']}, {top['confidence']:.2f})"
        elif rep["skipped"]:
            msg = rep["skipped"][0]
        else:
            msg = agent.get("error") or "No location found"
        stats = {"candidates": len(cands), "turns": agent.get("turns", 0), **(agent.get("usage") or {})}
        return ModuleResult(findings=findings, stats=stats, message=msg)


def _radius(m: float) -> str:
    return f"{m / 1000:.0f} km" if m >= 1000 else f"{m:.0f} m"
