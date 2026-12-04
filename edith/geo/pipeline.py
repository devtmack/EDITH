"""One call that runs the whole photo workflow: metadata, optional Vision and GeoCLIP, then the agent."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from . import vision as vision_api
from .agent import AgentResult, locate
from .config import GeoSettings
from .metadata import PhotoMetadata, extract
from .geomath import tier_for_radius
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


def analyse(image_bytes: bytes, filename: str, geo: GeoSettings, *, note: str = "", client: Any = None,
            proxy: str | None = None, od=None, http=None, run_agent: bool | None = None) -> dict:
    md = extract(image_bytes, filename)
    report: dict[str, Any] = {"metadata": md.to_dict(), "candidates": [], "agent": None, "vision": None,
                              "skipped": []}
    cands: list[Candidate] = []
    if md.gps:
        cands.append(from_exif(md.gps.lat, md.gps.lon, md.gps.accuracy_m, edited(md), md.gps.source))

    vision = None
    if geo.google_vision_key:
        try:
            vision = vision_api.annotate(image_bytes, geo, client=http)
        except Exception as e:  # keep going without it
            vision = {"error": f"Google Vision failed: {type(e).__name__}"}
        report["vision"] = vision
    prior = None
    if geo.geoclip:
        from .geoclip_prior import predict

        prior = predict(image_bytes) or None
        report["geoclip"] = prior

    if run_agent is None:
        run_agent = geo.agent_on and (not md.gps or geo.always_agent or edited(md))
    if run_agent and geo.agent_on:
        res: AgentResult = locate(image_bytes, md, geo, client=client, note=note, vision=vision, prior=prior,
                                  od=od, http=http, proxy=proxy)
        report["agent"] = {k: v for k, v in asdict(res).items() if k not in ("candidates", "observations")}
        report["agent"]["observations"] = len(res.observations)
        cands += res.candidates
    elif not geo.agent_on:
        report["skipped"].append("Claude agent is off (no ANTHROPIC_API_KEY).")
    else:
        report["skipped"].append("The file has GPS, so the agent was not run. Set EDITH_GEO_ALWAYS_AGENT=true to have it "
                                 "check the picture against the GPS too.")
    if vision and not vision.get("error") and not (run_agent and geo.agent_on):
        cands += landmark_candidates(vision)
    report["candidates"] = [c.to_dict() for c in cands]
    return report
