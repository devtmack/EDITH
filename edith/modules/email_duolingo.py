"""The Duolingo account behind an email (free, no key).

Duolingo's public user API answers a lookup by email with the account's public
profile: username, display name, picture, sign-up date, profile country, the
courses being learned, streak and XP, and whether the account is linked to
Google, Facebook or a phone number. The answer comes from Duolingo itself, so
a match is rated high.
"""

from __future__ import annotations

import httpx

from ..enrich import event, picture_url
from . import Finding, Module, ModuleResult

API = "https://www.duolingo.com/2017-06-30/users"
# Duolingo's edge turns away clients that don't look like a browser.
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def _picture(p) -> str | None:
    url = picture_url(p)
    if not url or "default" in url.rsplit("/", 1)[-1]:
        return None
    return url if url.rstrip("/").endswith(("/xlarge", "/large")) else url.rstrip("/") + "/xlarge"


def finding_from_user(u: dict) -> Finding:
    username = str(u.get("username") or "")
    name = str(u.get("name") or "").strip()
    courses = [
        {"title": c.get("title"), "language": c.get("learningLanguage"), "xp": c.get("xp")}
        for c in (u.get("courses") or []) if c.get("title")
    ]
    links = {k: bool(u.get(k)) for k in ("hasGoogleId", "hasFacebookId", "hasPhoneNumber", "emailVerified") if k in u}
    country = str(u.get("profileCountry") or "").strip()
    picture = _picture(u.get("picture"))
    created = event(u.get("creationDate"), "Duolingo account created")
    linked_to = [label for key, label in (("hasGoogleId", "Google"), ("hasFacebookId", "Facebook"),
                                          ("hasPhoneNumber", "a phone number")) if links.get(key)]
    summary = " · ".join(x for x in (
        name,
        f"learning {', '.join(c['title'] for c in courses[:3])}" if courses else "",
        f"linked to {', '.join(linked_to)}" if linked_to else "",
    ) if x)
    stats = {k: u[v] for k, v in (("streak", "streak"), ("xp", "totalXp")) if isinstance(u.get(v), int)}
    return Finding(
        site=f"Duolingo: {username}" if username else "Duolingo",
        url=f"https://www.duolingo.com/profile/{username}" if username else "https://www.duolingo.com",
        confidence="high",
        summary=summary,
        data={
            "domain": "duolingo.com",
            "usernames": [username] if username else [],
            "names": [name] if name else [],
            "locations": [country] if country else [],
            "avatars": [picture] if picture else [],
            "events": [created] if created else [],
            "bio": str(u.get("bio") or "").strip(),
            "stats": stats,
            "courses": courses,
            "account_links": links,
            "has_plus": bool(u.get("hasPlus")),
            "duolingo_id": u.get("id"),
        },
    )


class DuolingoModule(Module):
    name = "duolingo"
    label = "Duolingo account by email"
    kinds = ("email",)
    description = "Duolingo's public profile for the account with this email."

    def run(self, query: str, settings, client: httpx.Client | None = None) -> ModuleResult:
        own = client is None
        client = client or httpx.Client(timeout=15, proxy=settings.proxy)
        try:
            r = client.get(API, params={"email": query}, headers={"User-Agent": UA, "Accept": "application/json"})
        finally:
            if own:
                client.close()
        if r.status_code in (403, 429):
            raise RuntimeError(f"Duolingo refused the lookup (HTTP {r.status_code}); try again later")
        r.raise_for_status()
        try:
            users = r.json().get("users") or []
        except (ValueError, AttributeError):
            raise RuntimeError("Duolingo sent something other than its usual answer") from None
        findings = [finding_from_user(u) for u in users if isinstance(u, dict)]
        if not findings:
            return ModuleResult(stats={"found": 0}, message="No Duolingo account with this email")
        return ModuleResult(findings=findings, stats={"found": len(findings)},
                            message=f"Duolingo account found: {', '.join(f.data['usernames'][0] for f in findings if f.data['usernames'])}")
