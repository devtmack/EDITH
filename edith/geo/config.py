"""Settings for photo geolocation, read from the environment (and .env via edith.config).

Kept apart from edith.config.Settings so the geolocation module plugs in without
changing the core settings. Every paid source stays off until its key is set.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from ..config import _bool, _int


@dataclass(frozen=True)
class GeoSettings:
    # Which model reads the photo: auto (Claude if its key is set, else Gemini if its key
    # is set, else GeoCLIP alone), claude, gemini, or geoclip (local model only).
    backend: str = "auto"

    # Claude (the reasoning agent). Off without a key.
    anthropic_api_key: str | None = None
    model: str = "claude-opus-5-5"
    effort: str = "high"  # low | medium | high | xhigh | max
    max_turns: int = 24
    web_search: bool = False  # Claude's server-side web search; extra cost, sends queries out
    always_agent: bool = False  # also run the agent when the file already has GPS (to cross-check it)

    # Gemini (one pass over the photo, then OSM checks). Off without a key. Google says
    # free-tier content is used to improve its products, so photos sent on a free key may be kept.
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.8-flash"
    gemini_url: str = "https://generativelanguage.googleapis.com/v1beta"

    # Google Cloud: Vision (landmarks, logos, OCR, web matches) and Street View Static.
    google_vision_key: str | None = None
    google_vision_web: bool = True  # also run Web Detection (reverse image search)
    google_maps_key: str | None = None

    # Mapillary street-level photos (free token).
    mapillary_token: str | None = None

    # Free OpenStreetMap services. Point these at your own instances if you run them.
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    overpass_url: str = "https://overpass-api.de/api/interpreter"
    contact: str = ""  # optional contact appended to the User-Agent, as OSM's policy asks

    # GeoCLIP local model (pip install "edith[geoclip]"). Free, runs on your machine. On by
    # default; it only does anything once the package is installed.
    geoclip: bool = True
    # Load GeoCLIP when the app starts rather than on the first photo.
    geoclip_preload: bool = False

    upload_max_mb: int = 25

    @classmethod
    def from_env(cls) -> "GeoSettings":
        e = os.environ.get
        return cls(
            backend=(e("EDITH_GEO_BACKEND") or "auto").strip().lower(),
            anthropic_api_key=e("ANTHROPIC_API_KEY") or None,
            model=e("EDITH_GEO_MODEL") or "claude-opus-5-5",
            effort=(e("EDITH_GEO_EFFORT") or "high").lower(),
            max_turns=max(4, _int(e("EDITH_GEO_MAX_TURNS"), 24)),
            web_search=_bool(e("EDITH_GEO_WEB_SEARCH")),
            always_agent=_bool(e("EDITH_GEO_ALWAYS_AGENT")),
            gemini_api_key=e("GEMINI_API_KEY") or None,
            gemini_model=e("EDITH_GEMINI_MODEL") or "gemini-3.8-flash",
            gemini_url=(e("EDITH_GEMINI_URL") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/"),
            google_vision_key=e("GOOGLE_VISION_API_KEY") or None,
            google_vision_web=_bool(e("EDITH_GEO_VISION_WEB"), True),
            google_maps_key=e("GOOGLE_MAPS_API_KEY") or None,
            mapillary_token=e("MAPILLARY_TOKEN") or None,
            nominatim_url=(e("EDITH_NOMINATIM_URL") or "https://nominatim.openstreetmap.org").rstrip("/"),
            overpass_url=e("EDITH_OVERPASS_URL") or "https://overpass-api.de/api/interpreter",
            contact=e("EDITH_CONTACT") or "",
            geoclip=_bool(e("EDITH_GEOCLIP"), True),
            geoclip_preload=_bool(e("EDITH_GEOCLIP_PRELOAD")),
            upload_max_mb=max(1, _int(e("EDITH_UPLOAD_MAX_MB"), 25)),
        )

    @property
    def agent_on(self) -> bool:
        """The Claude agent can run (its key is set)."""
        return bool(self.anthropic_api_key)

    @property
    def reasoner(self) -> str | None:
        """The model that reads the photo: "claude", "gemini", or None (GeoCLIP or nothing)."""
        b = self.backend
        if b == "claude":
            return "claude" if self.anthropic_api_key else None
        if b == "gemini":
            return "gemini" if self.gemini_api_key else None
        if b in ("geoclip", "none", "local"):
            return None
        if self.anthropic_api_key:
            return "claude"
        return "gemini" if self.gemini_api_key else None

    @property
    def user_agent(self) -> str:
        ua = "EDITH-OSINT/0.1 (personal research tool)"
        return f"{ua} {self.contact}".strip() if self.contact else ua
