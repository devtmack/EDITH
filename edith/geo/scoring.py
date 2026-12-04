"""Keep stated confidence honest.

A model's own confidence number is not trusted on its own. A candidate's
confidence is capped by how many independent checks actually landed near it:

  no check near it            -> at most 0.55 (a guess from the picture alone)
  one independent source      -> at most 0.80
  two or more sources         -> at most 0.95
  GPS written in the file     -> 0.90 (0.70 if the file was edited)

"Near" means within max(2 x the candidate's radius, 1 km). A source is a
search that found something by name or feature (OSM geocode, OSM tag search,
Overpass, a Google Vision landmark), or street-level imagery the agent
compared and called a strong match.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .geomath import haversine_km, tier_for_radius

CAPS = {0: 0.55, 1: 0.80}
CAP_MANY = 0.95
SEARCH_SOURCES = {"geocode", "osm_search_names", "overpass_query", "vision_landmark"}
IMAGERY_SOURCES = {"street_view", "mapillary_nearby"}


@dataclass
class Observation:
    """A coordinate that a tool returned during the investigation."""

    tool: str
    lat: float
    lon: float
    label: str = ""
    call_id: str = ""


@dataclass
class Candidate:
    lat: float
    lon: float
    radius_m: float
    confidence: float  # 0..1, after calibration
    place: str = ""
    reasoning: str = ""
    evidence: list[str] = field(default_factory=list)
    visual_match: str = "none"  # none | partial | strong (street-level imagery compared)
    stated_confidence: float = 0.0  # what the model said, before the cap
    verified_by: list[str] = field(default_factory=list)
    tier: str = ""
    label: str = ""
    source: str = "agent"

    def to_dict(self) -> dict:
        return asdict(self)


def label_for(conf: float) -> str:
    return "high" if conf >= 0.7 else "medium" if conf >= 0.4 else "low"


def _near(c: Candidate, o: Observation) -> bool:
    limit_km = max(2 * c.radius_m, 1000) / 1000
    return haversine_km(c.lat, c.lon, o.lat, o.lon) <= limit_km


def calibrate(c: Candidate, observations: list[Observation]) -> Candidate:
    sources: list[str] = []
    seen_calls: set[str] = set()
    for o in observations:
        if not _near(c, o):
            continue
        key = o.call_id or f"{o.tool}:{o.lat:.4f},{o.lon:.4f}"
        if key in seen_calls:
            continue
        if o.tool in SEARCH_SOURCES:
            seen_calls.add(key)
            sources.append(f"{o.tool}: {o.label}"[:160] if o.label else o.tool)
        elif o.tool in IMAGERY_SOURCES and c.visual_match == "strong":
            seen_calls.add(key)
            sources.append(f"{o.tool}: strong visual match")
    cap = CAPS.get(len(sources), CAP_MANY)
    c.stated_confidence = max(0.0, min(1.0, float(c.stated_confidence or c.confidence)))
    c.confidence = round(min(c.stated_confidence, cap), 2)
    c.verified_by = sources
    c.tier = tier_for_radius(c.radius_m)
    c.label = label_for(c.confidence)
    return c


def from_exif(lat: float, lon: float, accuracy_m: float | None, edited: bool, source: str = "exif") -> Candidate:
    conf = 0.7 if edited else 0.9
    radius = max(accuracy_m or 30.0, 10.0)
    c = Candidate(lat=lat, lon=lon, radius_m=radius, confidence=conf, stated_confidence=conf,
                  place="", reasoning="Coordinates written into the file by the camera or phone.",
                  evidence=[f"GPS in {source.upper()} data"], source=source,
                  verified_by=[f"{source} GPS"])
    c.tier = tier_for_radius(radius)
    c.label = label_for(conf)
    return c
