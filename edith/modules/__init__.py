"""Lookup modules. Each one takes a query of a kind it accepts and returns findings.

To add a module (photo metadata, image geolocation, ...): subclass Module, set
`name`, `label` and `kinds`, implement `run`, and add it to `all_modules()`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping

    from ..config import Settings

CONFIDENCE = ("high", "medium", "low")

# Statuses worth a second try: the server's problem, not ours.
RETRY_STATUS = {408, 425, 500, 502, 503, 504}


def retry_after_seconds(headers: "Mapping[str, str]", default: float = 30.0) -> float:
    """Seconds to wait from a Retry-After header, in either form the RFC allows
    (delay-seconds or an HTTP date). Clamped to an hour."""
    raw = str(headers.get("retry-after") or "").strip()
    if not raw:
        return default
    try:
        return max(1.0, min(float(raw), 3600.0))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(raw)
        if when.tzinfo is None:
            when = when.replace(tzinfo=__import__("datetime").timezone.utc)
        left = when.timestamp() - time.time()
        return max(1.0, min(left, 3600.0))
    except (TypeError, ValueError):
        return default


@dataclass
class Finding:
    site: str
    url: str = ""
    confidence: str = "medium"
    summary: str = ""
    # Free-form details. Recognised keys used for cross-checking:
    #   names, usernames, emails, phones, links, locations: lists of strings
    #   avatars: profile picture URLs; events: [{"date", "what"}] for the timeline;
    #   bio, stats, work: profile details (see edith.enrich)
    #   domain: the site's domain
    #   lead: True for search links / ideas rather than confirmed hits
    #   candidates: [[kind, value], ...] identifiers worth searching next
    data: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.confidence not in CONFIDENCE:
            raise ValueError(f"bad confidence {self.confidence!r}")


@dataclass
class ModuleResult:
    findings: list[Finding] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    message: str = ""


class Module:
    name: str = ""
    label: str = ""
    kinds: tuple[str, ...] = ()
    description: str = ""
    wants_kind: bool = False  # run() also receives kind=... (modules handling several kinds)
    wants_cache: bool = False  # run() also receives cache=<Database> for cache_get/cache_set

    def enabled(self, settings: "Settings") -> tuple[bool, str]:
        """Return (enabled, reason-if-not)."""
        return True, ""

    def run(self, query: str, settings: "Settings") -> ModuleResult:  # pragma: no cover
        raise NotImplementedError


def all_modules() -> list[Module]:
    from .email_duolingo import DuolingoModule
    from .email_github import GithubEmailModule
    from .email_gravatar import GravatarModule
    from .email_hibp import HibpModule
    from .email_holehe import HoleheModule
    from .email_pgp import PgpModule
    from .email_xposedornot import XposedOrNotModule
    from .image_geolocate import ImageGeolocateModule
    from .image_metadata import ImageMetadataModule
    from .leads import LeadsModule
    from .name_github import GithubNameModule
    from .phone_info import PhoneInfoModule
    from .phone_twilio import TwilioLookupModule
    from .username_maigret import MaigretModule

    return [
        MaigretModule(),
        HoleheModule(),
        GravatarModule(),
        GithubEmailModule(),
        DuolingoModule(),
        PgpModule(),
        XposedOrNotModule(),
        HibpModule(),
        PhoneInfoModule(),
        TwilioLookupModule(),
        GithubNameModule(),
        LeadsModule(),
        ImageMetadataModule(),
        ImageGeolocateModule(),
    ]


def modules_for(kind: str, modules: list[Module] | None = None) -> list[Module]:
    return [m for m in (modules if modules is not None else all_modules()) if kind in m.kinds]
