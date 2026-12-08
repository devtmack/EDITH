"""Breach names for an email from Have I Been Pwned (paid API key).

Shows which known breaches an email appears in and what kinds of data each
breach exposed. It never fetches or stores passwords, cookies or log contents;
HIBP's API doesn't return them either.

Off unless HIBP_API_KEY is set.
"""

from __future__ import annotations

import re
import time
from urllib.parse import quote

import httpx

from . import Finding, Module, ModuleResult, retry_after_seconds

API = "https://haveibeenpwned.com/api/v3/breachedaccount/{}"
MAX_AGE = 24 * 3600
_TAG_RE = re.compile(r"<[^>]+>")


def rate_breach(b: dict) -> str:
    if b.get("IsFabricated") or b.get("IsSpamList"):
        return "low"
    return "high" if b.get("IsVerified") else "medium"


def breach_finding(b: dict) -> Finding:
    """A finding for one breach in HIBP's breach model (catalog or per-account)."""
    classes = list(b.get("DataClasses") or [])
    flags = [
        label
        for key, label in (
            ("IsVerified", "verified"),
            ("IsFabricated", "fabricated"),
            ("IsSpamList", "spam list"),
            ("IsSensitive", "sensitive"),
            ("IsStealerLog", "stealer log"),
            ("IsRetired", "retired"),
        )
        if b.get(key)
    ]
    return Finding(
        site=b.get("Title") or b.get("Name") or "Unknown breach",
        url=f"https://haveibeenpwned.com/PwnedWebsites#{quote(b.get('Name') or '')}",
        confidence=rate_breach(b),
        summary=f"{b.get('BreachDate', '?')}: {', '.join(classes[:6])}",
        data={
            "domain": (b.get("Domain") or "").lower(),
            "breach": b.get("Name"),
            "breach_date": b.get("BreachDate"),
            "pwn_count": b.get("PwnCount"),
            "data_classes": classes,
            "flags": flags,
            "description": _TAG_RE.sub("", b.get("Description") or "").strip(),
        },
    )


def findings_from_breaches(breaches: list[dict]) -> ModuleResult:
    findings = [
        breach_finding(b) for b in sorted(breaches, key=lambda x: x.get("BreachDate") or "", reverse=True)
    ]
    return ModuleResult(
        findings=findings,
        stats={"breaches": len(findings)},
        message=f"In {len(findings)} known breach{'es' if len(findings) != 1 else ''}",
    )


class HibpModule(Module):
    name = "hibp"
    label = "Breach names (Have I Been Pwned, paid)"
    kinds = ("email",)
    description = "Which known data breaches this email appears in. Names and dates only."
    wants_cache = True  # paid per request: cache the answer like XposedOrNot does

    def enabled(self, settings) -> tuple[bool, str]:
        if not settings.hibp_api_key:
            return False, "Off: no HIBP_API_KEY set"
        return True, ""

    def run(self, query: str, settings, cache=None, client: httpx.Client | None = None) -> ModuleResult:
        key = f"hibp:{query.lower()}"
        if cache is not None:
            cached = cache.cache_get(key, MAX_AGE)
            if cached is not None:
                if not cached:
                    return ModuleResult(stats={"breaches": 0}, message="Not in any known breach")
                return findings_from_breaches(cached)
        own = client is None
        client = client or httpx.Client(timeout=20, proxy=settings.proxy)
        headers = {"hibp-api-key": settings.hibp_api_key or "", "User-Agent": "EDITH-OSINT"}
        url = API.format(quote(query, safe=""))
        try:
            for attempt in range(3):
                r = client.get(url, params={"truncateResponse": "false"}, headers=headers)
                if r.status_code != 429 or attempt == 2:
                    break
                # HIBP's Core 1 plan allows 10 requests a minute; honour Retry-After.
                time.sleep(min(retry_after_seconds(r.headers, 6), 30))
        finally:
            if own:
                client.close()
        if r.status_code == 404:
            if cache is not None:
                cache.cache_set(key, [])
            return ModuleResult(stats={"breaches": 0}, message="Not in any known breach")
        if r.status_code == 401:
            raise RuntimeError("HIBP rejected the API key (401)")
        if r.status_code == 429:
            raise RuntimeError("HIBP rate limit reached (10 a minute on Core 1); try again shortly")
        r.raise_for_status()
        data = r.json()
        if cache is not None:
            cache.cache_set(key, data)
        return findings_from_breaches(data)
