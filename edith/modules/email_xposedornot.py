"""Breach names for an email from XposedOrNot (free, no key, MIT-licensed API).

XposedOrNot returns the breaches an email appears in and what each one exposed.
EDITH matches each breach against HIBP's free public breach catalog to fill in
the date, size, exposed data types and verified/fabricated flags, and rates
confidence from those flags. Only names and data types are shown, never
contents.

The free API is for personal, low-volume use: about 2 requests a second, 25 an
hour, 100 a day per IP. Results are cached for a day and 429s are retried once
after the Retry-After delay.
"""

from __future__ import annotations

import random
import threading
import time

import httpx

from . import RETRY_STATUS, Finding, Module, ModuleResult, retry_after_seconds
from .breach_catalog import load_catalog
from .email_hibp import breach_finding

API = "https://api.xposedornot.com/v1/breach-analytics"
MAX_AGE = 24 * 3600
LIMIT_KEY = ":limited"  # short negative cache after a 429, so retries don't fan the fire
_PASSWORD_RISK = {
    "plaintext": "passwords stored in plain text",
    "easytocrack": "passwords weakly hashed",
    "hardtocrack": "passwords strongly hashed",
}
_pace_lock = threading.Lock()
_last_call = 0.0


def _pace() -> None:
    """Stay under the ~2 requests/second limit across worker threads."""
    global _last_call
    with _pace_lock:
        wait = 0.6 - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()


def parse_details(body: dict) -> list[dict]:
    exposed = (body or {}).get("ExposedBreaches") or {}
    details = exposed.get("breaches_details") if isinstance(exposed, dict) else None
    return [d for d in (details or []) if isinstance(d, dict) and d.get("breach")]


def findings_from_details(details: list[dict], catalog=None) -> ModuleResult:
    findings: list[Finding] = []
    unmatched = 0
    for d in details:
        name = str(d["breach"])
        xon_classes = [c.strip() for c in str(d.get("xposed_data") or "").split(";") if c.strip()]
        match = catalog.match(name, d.get("domain")) if catalog else None
        if match:
            f = breach_finding(match)
            # Keep any data types XposedOrNot lists that the catalog doesn't.
            for c in xon_classes:
                if c not in f.data["data_classes"]:
                    f.data["data_classes"].append(c)
        else:
            unmatched += 1
            verified = str(d.get("verified") or "").lower() == "yes"
            f = Finding(
                site=name,
                url=f"https://xposedornot.com/xposed#{name}",
                confidence="medium",
                summary=f"{d.get('xposed_date') or '?'}: {', '.join(xon_classes[:6])}",
                data={
                    "domain": (d.get("domain") or "").lower(),
                    "breach": name,
                    "breach_date": d.get("xposed_date"),
                    "pwn_count": d.get("xposed_records"),
                    "data_classes": xon_classes,
                    "flags": (["verified by XposedOrNot"] if verified else []) + ["not in HIBP catalog"],
                    "description": "",
                },
            )
        risk = _PASSWORD_RISK.get(str(d.get("password_risk") or "").lower())
        if risk:
            f.data["flags"].append(risk)
        f.data["source"] = "xposedornot"
        findings.append(f)
    findings.sort(key=lambda f: str(f.data.get("breach_date") or ""), reverse=True)
    msg = f"In {len(findings)} known breach{'es' if len(findings) != 1 else ''}"
    if catalog is None and findings:
        msg += "; breach catalog unavailable, data types from XposedOrNot only"
    elif unmatched:
        msg += f"; {unmatched} not in HIBP's catalog"
    return ModuleResult(findings=findings, stats={"breaches": len(findings), "unmatched": unmatched}, message=msg)


class XposedOrNotModule(Module):
    name = "xposedornot"
    label = "Breach names (XposedOrNot, free)"
    kinds = ("email",)
    description = "Which known breaches this email appears in and what each exposed. Free, no key."
    wants_cache = True

    def enabled(self, settings) -> tuple[bool, str]:
        if not settings.xposedornot_enabled:
            return False, "Off: EDITH_XPOSEDORNOT=false"
        return True, ""

    def run(self, query: str, settings, cache=None, client: httpx.Client | None = None) -> ModuleResult:
        key = f"xon:{query.lower()}"
        if cache is not None:
            limited = cache.cache_get(key + LIMIT_KEY, 3600)
            if isinstance(limited, dict) and limited.get("until", 0) > time.time():
                left = max(1, int(limited["until"] - time.time()) // 60)
                raise RuntimeError(
                    f"XposedOrNot's free limit (25 an hour, 100 a day per IP) was hit; about {left} min to wait")
        body = cache.cache_get(key, MAX_AGE) if cache is not None else None
        own = client is None
        client = client or httpx.Client(timeout=30, proxy=settings.proxy)
        try:
            if body is None:
                body = self._fetch(client, query, cache, key)
            details = parse_details(body)
            catalog = load_catalog(cache, client=client) if details else None
        finally:
            if own:
                client.close()
        if not details:
            return ModuleResult(stats={"breaches": 0}, message="Not in any known breach")
        return findings_from_details(details, catalog)

    def _fetch(self, client: httpx.Client, query: str, cache, key: str) -> dict:
        """One lookup, with retries for the failures that are worth retrying.
        A 429 is the free-tier hourly/daily cap: waiting seconds can't clear it, so it
        fails at once with a readable message and is remembered for the next attempt."""
        last = "no response"
        for attempt in range(3):
            _pace()
            try:
                r = client.get(API, params={"email": query}, headers={"User-Agent": "EDITH-OSINT"})
            except httpx.TimeoutException as e:
                last = f"timed out ({type(e).__name__})"
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1) + random.uniform(0, 1))
                    continue
                break
            if r.status_code == 429:
                wait = retry_after_seconds(r.headers, 180)
                if cache is not None:
                    cache.cache_set(key + LIMIT_KEY, {"until": time.time() + wait})
                raise RuntimeError(
                    "XposedOrNot's free limit reached (25 an hour, 100 a day per IP). "
                    f"Lookups resume by themselves in about {max(1, int(wait) // 60)} min.")
            if r.status_code in RETRY_STATUS and attempt < 2:
                time.sleep(1.5 * (attempt + 1) + random.uniform(0, 1))
                continue
            if r.status_code == 404:
                body: dict = {}
            else:
                if r.status_code >= 400:
                    raise RuntimeError(
                        f"XposedOrNot answered HTTP {r.status_code}: {(r.text or '')[:160].strip()}")
                try:
                    body = r.json()
                except ValueError:
                    raise RuntimeError(
                        "XposedOrNot returned something that isn't JSON "
                        f"(HTTP {r.status_code}): {(r.text or '')[:160].strip()}") from None
            if cache is not None:
                cache.cache_set(key, body)
            return body
        raise RuntimeError(f"XposedOrNot unreachable after 3 tries: {last}")
