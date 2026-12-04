"""Username search across ~3,000 sites with Maigret (MIT).

Accuracy notes:
- Sites Maigret marks as disabled (known broken) are skipped.
- Profile pages are parsed for identity data (names, linked accounts); a hit that
  yields such data is rated high, since the page clearly belongs to a real profile.
- Hits from sites checked by page text are medium; hits from status-code or
  redirect checks, which are prone to soft-404 false positives, are low.
- "Unknown" results (blocked, timed out, captcha) are counted, never shown as hits.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any
from urllib.parse import urlparse

from . import Finding, Module, ModuleResult

_db_lock = threading.Lock()
_db_cache: Any = None

# ids_data keys that carry a person's name / location.
_NAME_KEYS = ("fullname", "name", "full_name", "first_name", "display_name", "nickname")
_LOCATION_KEYS = ("location", "country", "city")


def _load_db():
    global _db_cache
    with _db_lock:
        if _db_cache is None:
            from maigret import MaigretDatabase
            from maigret.db_updater import BUNDLED_DB_PATH

            # Maigret logs one line per site that tweaks its engine; not useful here.
            logging.getLogger("maigret.sites").setLevel(logging.ERROR)
            _db_cache = MaigretDatabase().load_from_path(BUNDLED_DB_PATH)
        return _db_cache


def _status_name(status: Any) -> str:
    inner = getattr(status, "status", None)
    return str(getattr(inner, "value", inner) or "")


def rate_hit(check_type: str, is_similar: bool, has_ids: bool) -> str:
    if is_similar:
        return "low"
    if has_ids:
        return "high"
    if check_type == "message":
        return "medium"
    return "low"


def findings_from_results(results: dict[str, dict]) -> ModuleResult:
    findings: list[Finding] = []
    counts = {"checked": 0, "found": 0, "not_found": 0, "unknown": 0}
    for site_name, info in results.items():
        counts["checked"] += 1
        status = info.get("status")
        state = _status_name(status)
        if state == "Claimed":
            counts["found"] += 1
        elif state in ("Available", "Illegal"):
            counts["not_found"] += 1
            continue
        else:
            counts["unknown"] += 1
            continue

        site = info.get("site")
        check_type = getattr(site, "check_type", "") or ""
        ids = dict(getattr(status, "ids_data", None) or {})
        url = info.get("url_user") or getattr(status, "site_url_user", "") or ""
        confidence = rate_hit(check_type, bool(info.get("is_similar")), bool(ids))

        names = [str(ids[k]) for k in _NAME_KEYS if ids.get(k)]
        locations = [str(ids[k]) for k in _LOCATION_KEYS if ids.get(k)]
        usernames = sorted((info.get("ids_usernames") or {}).keys())
        links = list(info.get("ids_links") or [])
        domain = urlparse(getattr(site, "url_main", "") or url).netloc.lower().removeprefix("www.")
        summary_bits = [n for n in names[:1]] + [loc for loc in locations[:1]]
        findings.append(
            Finding(
                site=site_name,
                url=url,
                confidence=confidence,
                summary=" · ".join(summary_bits),
                data={
                    "domain": domain,
                    "check_type": check_type,
                    "tags": list(getattr(status, "tags", None) or getattr(site, "tags", []) or []),
                    "names": names,
                    "locations": locations,
                    "usernames": usernames,
                    "links": links,
                    "profile_fields": {k: str(v) for k, v in ids.items()},
                },
            )
        )
    counts["by_confidence"] = {
        c: sum(1 for f in findings if f.confidence == c) for c in ("high", "medium", "low")
    }
    msg = f"Found on {counts['found']} of {counts['checked']} sites"
    if counts["unknown"]:
        msg += f"; {counts['unknown']} couldn't be checked (blocked or timed out)"
    return ModuleResult(findings=findings, stats=counts, message=msg)


class MaigretModule(Module):
    name = "maigret"
    label = "Accounts by username (Maigret)"
    kinds = ("username",)
    description = "Checks which sites have an account with this exact username."

    def run(self, query: str, settings) -> ModuleResult:
        from maigret import search

        db = _load_db()
        sites = db.ranked_sites_dict(top=settings.maigret_top_sites, disabled=False, id_type="username")
        logger = logging.getLogger("edith.maigret")
        logger.setLevel(logging.ERROR)
        results = asyncio.run(
            search(
                username=query,
                site_dict=dict(sites),
                logger=logger,
                proxy=settings.proxy,
                timeout=settings.maigret_timeout,
                is_parsing_enabled=True,
                id_type="username",
                no_progressbar=True,
                retries=1,
            )
        )
        return findings_from_results(results)
