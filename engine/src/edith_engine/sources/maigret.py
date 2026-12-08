"""The Maigret sweep: one username, ~15k sites, and the honesty layer it needs.

Maigret is the broadest coverage available, and it is also the reason the old engine
could not be trusted: it reports a hit when a status code merely looked right. So the
library does the fetching and this module does the judging — every hit is classified
(`maigret_scoring.classify`) and scored (`judge`) before it can become a claim, and a
non-positive verdict is dropped rather than written down as "not found".

Mirror sites are a known limit: Maigret lists some (dumpor for Instagram), so an
account it finds there is published under the mirror's domain. The claim is still true
of that site; it is just not the canonical platform.

The library is optional. Without it the source disables itself with a reason instead of
importing at module load and breaking the engine for everyone who does not want it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from ..model import Basis, Entity, Kind, Match, Predicate
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult
from .maigret_scoring import Evidence, classify, judge

DEFAULT_TOP = 1000  # the whole ranked catalog; a deep run is minutes, by design


def _top(env: dict | None = None) -> int:
    raw = str((env or {}).get("EDITH_MAIGRET_TOP") or "").strip()
    try:
        return max(1, int(raw)) if raw else DEFAULT_TOP
    except ValueError:
        return DEFAULT_TOP


@dataclass(frozen=True)
class Hit:
    """One site's answer, reduced to what the scoring table needs."""

    site: str
    url: str
    status: int
    check_type: str
    found: bool
    is_similar: bool = False
    has_presence_markers: bool = False
    has_absence_markers: bool = False
    platform: str = ""  # the site's own domain, not whatever URL it probed
    data: dict = field(default_factory=dict)
    links: list[str] = field(default_factory=list)  # profile links the page published


class Backend(Protocol):
    async def search(self, username: str, top: int) -> list[Hit]: ...


class Unavailable(Exception):
    """Maigret is not installed, or its database could not be read."""


class LibraryBackend:
    """Runs the real Maigret library and maps its results."""

    def __init__(self, *, timeout: int = 10, connections: int = 20) -> None:
        self.timeout = timeout
        self.connections = connections

    @staticmethod
    def available() -> bool:
        try:
            import maigret  # noqa: F401
        except Exception:
            return False
        return True

    async def search(self, username: str, top: int) -> list[Hit]:
        try:
            import maigret as package
            from maigret.checking import maigret as maigret_search
            from maigret.maigret import MaigretDatabase
        except Exception as exc:  # pragma: no cover - depends on the environment
            raise Unavailable(f"maigret is not importable: {type(exc).__name__}") from None

        try:
            database = MaigretDatabase().load_from_path(
                str(Path(package.__file__).parent / "resources" / "data.json")
            )
            sites = database.ranked_sites_dict(top=max(1, top))
        except Exception as exc:  # pragma: no cover
            raise Unavailable(f"maigret database unreadable: {type(exc).__name__}") from None

        results = await maigret_search(
            username,
            sites,
            logging.getLogger("edith.maigret"),
            timeout=self.timeout,
            is_parsing_enabled=True,
            max_connections=self.connections,
            no_progressbar=True,
        )

        hits: list[Hit] = []
        for name, result in results.items():
            site = sites.get(name)
            if site is None:
                continue
            # The library returns serialised dicts, not SiteResult objects, and there is
            # no `found` field: whether it found anything lives on the status enum.
            status_body = _field(result, "status")
            http_status = _field(result, "http_status")
            hits.append(
                Hit(
                    site=name,
                    url=str(_field(result, "url_user") or ""),
                    platform=_host(str(_field(result, "url_main") or ""))
                    or _host(str(_field(result, "url_user") or "")),
                    status=http_status if isinstance(http_status, int) else 0,
                    check_type=str(getattr(site, "check_type", "") or ""),
                    found=bool(
                        _field(result, "found", False)
                        or getattr(status_body, "is_found", False)
                    ),
                    is_similar=bool(_field(result, "is_similar", False)),
                    has_presence_markers=bool(getattr(site, "presense_strs", None)),
                    has_absence_markers=bool(getattr(site, "absence_strs", None)),
                    data=dict(_field(result, "ids_data") or {}),
                    links=[str(x) for x in (_field(result, "ids_links") or []) if isinstance(x, str)],
                )
            )
        return hits


def _field(result: object, key: str, default=None):
    """Read a result field whether the library hands back a dict or an object."""
    if isinstance(result, dict):
        return result.get(key, default)
    return getattr(result, key, default)


def _host(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").casefold()
    except ValueError:
        return ""
    return host.removeprefix("www.")


class MaigretSource(Source):
    """[Maigret] Accounts for a username across a large site list, scored by check type."""

    meta = SourceMeta(
        name="maigret",
        label="Maigret username sweep",
        accepts=frozenset({Kind.USERNAME}),
        produces=frozenset(
            {Kind.ACCOUNT, Kind.NAME, Kind.AVATAR, Kind.URL, Kind.LOCATION}
        ),
        basis=Basis.THIRD_PARTY,
        cost=Cost.QUOTA,
        rate=RateLimit(per_minute=1, concurrency=1),  # one call fans out to many sites
        citation="https://github.com/soxoj/maigret",
    )

    def __init__(self, backend: Backend | None = None, *, top: int | None = None) -> None:
        self.backend = backend or LibraryBackend()
        self.top = top if top is not None else DEFAULT_TOP

    def top_for(self, env) -> int:
        """EDITH_MAIGRET_TOP wins, so a quick run does not need a code change."""
        return self.top if self.top != DEFAULT_TOP else _top(env)

    def enabled(self, env) -> tuple[bool, str]:
        available = getattr(self.backend, "available", None)
        if available is not None and not available():
            return False, "maigret is not installed (pip install maigret)"
        # 50 sites is tens of seconds. That is a deliberate deep run, not a click.
        if str(env.get("EDITH_MAIGRET", "")).lower() not in ("1", "true", "yes", "on"):
            return False, "set EDITH_MAIGRET=1 to run the slow username sweep"
        return True, ""

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        try:
            hits = await self.backend.search(subject.value, self.top_for(ctx.secrets))
        except Unavailable as exc:
            return ctx.result(complete=False, stats={"reason": str(exc)})
        except Exception as exc:  # a library failure must not look like "no accounts"
            return ctx.result(complete=False, stats={"reason": f"{type(exc).__name__}"})

        checked = weak = 0
        for hit in hits:
            checked += 1
            evidence = classify(
                hit.check_type,
                has_presence_markers=hit.has_presence_markers,
                has_absence_markers=hit.has_absence_markers,
                is_similar=hit.is_similar,
                blocked=hit.status in (401, 403, 429, 999),
                status=hit.status,
            )
            # A marker list matching is not proof of a profile: archive.org and
            # wikipedia match on any handle. Without parsed profile data, treat it as
            # presence-only (C1's 0.45 row), not the 0.80 "both markers" row.
            if evidence in (Evidence.MESSAGE_BOTH, Evidence.URL_PRESENCE) and not hit.data:
                evidence = Evidence.MESSAGE_PRESENCE_ONLY
            verdict = judge(evidence)
            if not hit.found or not verdict.is_positive:
                weak += 1
                continue
            host = hit.platform or _host(hit.url)
            if not host:
                continue
            account = ctx.entity(Kind.ACCOUNT, f"{host}:{subject.value}", site=hit.site)
            ctx.claim(
                subject, Predicate.HAS_ACCOUNT, account,
                basis=verdict.basis, match=verdict.match, reliability=verdict.weight,
                url=hit.url, raw=verdict.reason,
            )
            self._profile(ctx, account, hit)

        return ctx.result(
            stats={"checked": checked, "accounts": checked - weak, "weak": weak},
        )

    def _profile(self, ctx: SourceContext, account: Entity, hit: Hit) -> None:
        data = hit.data if isinstance(hit.data, dict) else {}
        for key, predicate, kind in (
            ("fullname", Predicate.HAS_NAME, Kind.NAME),
            ("name", Predicate.HAS_NAME, Kind.NAME),
        ):
            value = str(data.get(key) or "").strip()
            if value:
                try:
                    ctx.claim(account, predicate, ctx.entity(kind, value),
                              basis=Basis.SELF, url=hit.url, raw=f"{hit.site} profile")
                except ValueError:
                    pass
                break
        for key in ("bio", "about", "description"):
            value = str(data.get(key) or "").strip()
            if value:
                ctx.claim(account, Predicate.HAS_BIO, value[:2000], basis=Basis.SELF, url=hit.url)
                break
        # A parsed profile sometimes carries the address outright: the fastest
        # handle -> email there is, when a site publishes one.
        for key in ("email", "email_address", "contact_email"):
            value = str(data.get(key) or "").strip()
            if "@" in value and "." in value.rsplit("@", 1)[-1]:
                try:
                    ctx.claim(account, Predicate.HAS_EMAIL, ctx.entity(Kind.EMAIL, value),
                              basis=Basis.SELF, match=Match.EXACT, url=hit.url,
                              raw=f"{hit.site} profile email")
                except ValueError:
                    pass
                break

        # Links out of the profile are where a personal site (and its mailto) is found.
        for link in hit.links[:5]:
            try:
                ctx.claim(account, Predicate.HAS_URL, ctx.entity(Kind.URL, link),
                          basis=Basis.SELF, url=hit.url, raw=f"{hit.site} profile link")
            except ValueError:
                continue

        avatar = str(data.get("avatar") or data.get("image") or "").strip()
        if avatar:
            try:
                ctx.claim(account, Predicate.HAS_AVATAR, ctx.entity(Kind.AVATAR, avatar),
                          basis=Basis.SELF, url=hit.url)
            except ValueError:
                pass
