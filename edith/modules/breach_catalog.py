"""HIBP's public breach catalog (free, no key): what each breach exposed.

Fetched once and cached for a day. Used to fill in data types and
verified/fabricated flags for breach names reported by other sources.
"""

from __future__ import annotations

import re

import httpx

CATALOG_URL = "https://haveibeenpwned.com/api/v3/breaches"
CACHE_KEY = "hibp:catalog"
MAX_AGE = 24 * 3600


def _key(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


class BreachCatalog:
    def __init__(self, breaches: list[dict]):
        self.breaches = breaches
        self._by: dict[str, dict] = {}
        for b in breaches:  # Name wins over Title on a clash
            for k in (_key(b.get("Title")), _key(b.get("Name"))):
                if k:
                    self._by[k] = b

    def match(self, name: str | None, domain: str | None = None) -> dict | None:
        hit = self._by.get(_key(name))
        if hit or not domain:
            return hit
        d = domain.lower().removeprefix("www.")
        same_domain = [b for b in self.breaches if (b.get("Domain") or "").lower() == d]
        return same_domain[0] if len(same_domain) == 1 else None


def load_catalog(cache=None, client: httpx.Client | None = None, proxy: str | None = None) -> BreachCatalog | None:
    """Return the catalog, or None if it can't be fetched (lookups still work without it)."""
    if cache is not None:
        cached = cache.cache_get(CACHE_KEY, MAX_AGE)
        if cached is not None:
            return BreachCatalog(cached)
    own = client is None
    client = client or httpx.Client(timeout=30, proxy=proxy)
    try:
        r = client.get(CATALOG_URL, headers={"User-Agent": "EDITH-OSINT"})
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError):
        return None
    finally:
        if own:
            client.close()
    if cache is not None:
        cache.cache_set(CACHE_KEY, data)
    return BreachCatalog(data)
