"""Public Gravatar profile for an email (free, no key needed).

Gravatar profiles are public by design and often carry a display name,
location and linked, verified accounts, which feed cross-checking. A profile
that exists is authoritative for that email, so it is rated high.
"""

from __future__ import annotations

import hashlib

import httpx

from ..enrich import event, picture_url
from . import Finding, Module, ModuleResult

API = "https://api.gravatar.com/v3/profiles/{}"


def email_hash(email: str) -> str:
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()


def finding_from_profile(p: dict) -> Finding:
    accounts = p.get("verified_accounts") or []
    links = [a.get("url") for a in accounts if a.get("url")]
    links += [lnk.get("url") for lnk in (p.get("links") or []) if lnk.get("url")]
    names = [n for n in (p.get("display_name"),) if n]
    locations = [p["location"]] if p.get("location") else []
    summary = " · ".join(
        x for x in (p.get("display_name"), p.get("job_title"), p.get("company"), p.get("location")) if x
    )
    return Finding(
        site="Gravatar",
        url=p.get("profile_url") or "",
        confidence="high",
        summary=summary,
        data={
            "domain": "gravatar.com",
            "names": names,
            "locations": locations,
            "links": links,
            "verified_accounts": [
                {"service": a.get("service_label") or a.get("service_type"), "url": a.get("url")}
                for a in accounts
            ],
            "avatar_url": p.get("avatar_url"),
            "avatars": [u for u in (picture_url(p.get("avatar_url")),) if u],
            "description": p.get("description"),
            "bio": p.get("description") or "",
            "work": [x for x in (p.get("job_title"), p.get("company")) if x],
            "events": [e for e in (event(p.get("registration_date"), "Gravatar profile created"),
                                   event(p.get("last_profile_edit"), "Gravatar profile edited")) if e],
        },
    )


class GravatarModule(Module):
    name = "gravatar"
    label = "Gravatar profile"
    kinds = ("email",)
    description = "Public Gravatar profile: name, location and linked accounts."

    def run(self, query: str, settings, client: httpx.Client | None = None) -> ModuleResult:
        own = client is None
        client = client or httpx.Client(timeout=15, proxy=settings.proxy)
        try:
            r = client.get(API.format(email_hash(query)), headers={"User-Agent": "EDITH-OSINT"})
        finally:
            if own:
                client.close()
        if r.status_code == 404:
            return ModuleResult(stats={"found": 0}, message="No public Gravatar profile")
        r.raise_for_status()
        return ModuleResult(
            findings=[finding_from_profile(r.json())],
            stats={"found": 1},
            message="Public Gravatar profile found",
        )
