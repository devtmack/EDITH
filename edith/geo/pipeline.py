"""One call that runs the whole photo workflow: metadata, optional Vision, then the visual models (GeoCLIP, Claude or Gemini)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Callable

from . import geoclip_prior
from . import vision as vision_api
from .agent import AgentResult, locate
from .config import GeoSettings
from .geomath import tier_for_radius
from .metadata import PhotoMetadata, extract
from .scoring import Candidate, from_exif, label_for


def landmark_candidates(vision: dict) -> list[Candidate]:
    """Without the agent, Vision landmarks are the only location source. One source caps at 0.8."""
    out = []
    for lm in vision.get("landmarks", []):
        if lm.get("lat") is None:
            continue
        conf = round(min(0.8, float(lm.get("score") or 0) * 0.8), 2)
        c = Candidate(lat=lm["lat"], lon=lm["lon"], radius_m=500, confidence=conf, stated_confidence=conf,
                      place=lm.get("name", ""), reasoning="Google Vision recognised this landmark.",
                      evidence=[f"Vision landmark score {lm.get('score')}"], source="vision",
                      verified_by=["vision_landmark"])
        c.tier, c.label = tier_for_radius(c.radius_m), label_for(conf)
        out.append(c)
    return out


def edited(md: PhotoMetadata) -> bool:
    return any("Edited or re-exported" in w for w in md.warnings)


def _run_claude(image_bytes, md, geo, *, client, note, vision, prior, od, http, proxy) -> AgentResult:
    return locate(image_bytes, md, geo, client=client, note=note, vision=vision, prior=prior, od=od, http=http,
                  proxy=proxy)


def _run_gemini(image_bytes, md, geo, *, client, note, vision, prior, od, http, proxy) -> AgentResult:
    from .gemini import locate as gemini_locate

    return gemini_locate(image_bytes, md, geo, http=http, note=note, vision=vision, prior=prior, od=od, proxy=proxy)


# The models that can read a photo, by GeoSettings.reasoner name. Add a backend by adding a
# function with this signature that returns an AgentResult, then teaching GeoSettings.reasoner its name.
REASONERS: dict[str, Callable[..., AgentResult]] = {"claude": _run_claude, "gemini": _run_gemini}
EXIF_SOURCES = ("exif", "xmp", "xmp-dji")
LABELS = {"claude": "Claude", "gemini": "Gemini", "geoclip": "GeoCLIP (local)", "vision": "Google Vision"}


def analyse(image_bytes: bytes, filename: str, geo: GeoSettings, *, note: str = "", client: Any = None,
            proxy: str | None = None, od=None, http=None, run_agent: bool | None = None,
            geoclip_model: Any = None) -> dict:
    """Metadata first; then, when the file has no usable GPS, the visual models.

    run_agent=False skips every model (metadata and Vision only); None decides from the file.
    """
    md = extract(image_bytes, filename)
    report: dict[str, Any] = {"metadata": md.to_dict(), "candidates": [], "agent": None, "vision": None,
                              "skipped": [], "backends": []}
    cands: list[Candidate] = []
    if md.gps:
        cands.append(from_exif(md.gps.lat, md.gps.lon, md.gps.accuracy_m, edited(md), md.gps.source))
        report["backends"].append("exif")

    vision = None
    if geo.google_vision_key:
        try:
            vision = vision_api.annotate(image_bytes, geo, client=http)
        except Exception as e:  # keep going without it
            vision = {"error": f"Google Vision failed: {type(e).__name__}"}
        report["vision"] = vision

    if run_agent is None:
        run_agent = not md.gps or geo.always_agent or edited(md)
    reasoner = geo.reasoner if run_agent else None

    prior = None
    if run_agent and geo.geoclip:
        if geoclip_model is not None or geoclip_prior.installed():
            prior = geoclip_prior.predict(image_bytes, model=geoclip_model) or None
            report["geoclip"] = prior
            if prior is None:
                report["skipped"].append("GeoCLIP ran but gave no answer (see the server log).")
        elif not reasoner:
            report["skipped"].append('GeoCLIP, the free local model, is not installed. Install it with '
                                     'pip install "edith[geoclip]" (needs PyTorch).')

    if reasoner:
        res = REASONERS[reasoner](image_bytes, md, geo, client=client, note=note, vision=vision, prior=prior,
                                  od=od, http=http, proxy=proxy)
        report["agent"] = {k: v for k, v in asdict(res).items() if k not in ("candidates", "observations")}
        report["agent"]["observations"] = len(res.observations)
        report["agent"]["backend"] = reasoner
        report["backends"].append(reasoner)
        cands += res.candidates
    elif run_agent:
        if prior:
            if od is None:
                from .opendata import OpenData

                od = OpenData(geo, proxy=proxy)
            cands += geoclip_prior.candidates(prior, od=od)
            report["backends"].append("geoclip")
        report["skipped"].append("Claude and Gemini are off (no ANTHROPIC_API_KEY or GEMINI_API_KEY), so no model "
                                 "read the text and signs in the photo.")
    else:
        report["skipped"].append("The file has GPS, so the visual models were not run. Set EDITH_GEO_ALWAYS_AGENT=true "
                                 "to have them check the picture against the GPS too.")
    if vision and not vision.get("error") and not reasoner:
        cands += landmark_candidates(vision)
        if vision.get("landmarks"):
            report["backends"].append("vision")
    first = [c for c in cands if c.source in EXIF_SOURCES]
    rest = sorted((c for c in cands if c.source not in EXIF_SOURCES), key=lambda c: c.confidence, reverse=True)
    report["candidates"] = [c.to_dict() for c in first + rest]
    return report
