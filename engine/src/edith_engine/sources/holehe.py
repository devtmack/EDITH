"""Email registration checks: does this address have an account on each site?

This is the holehe approach (MIT-adjacent, 121 checks): ask each site's own signup or
reset flow whether the address is known. The site answering "already registered" is the
platform asserting it, so the claim is `platform_observed` and `Match.EXACT` — this is
the one direction where an email legitimately identifies an account.

It is **opt-in** (`EDITH_HOLEHE=1`) for two reasons that are not technical:
every check is a request the site did not invite, which most sites' terms forbid, and
sites rate-limit or block the source IP when they notice. Run it from the server, not
from a residential address you care about.

Each check appends `{name, domain, method, rateLimit, exists}`; `exists` with
`rateLimit` false is a hit. Anything that raises is "couldn't check", never "not found".
"""

from __future__ import annotations

import asyncio
import os

import httpx

from ..model import Basis, Entity, Kind, Match, Predicate
from ..net import USER_AGENT
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult

TRUE = {"1", "true", "yes", "on"}
DEFAULT_CONCURRENCY = 8
DEFAULT_TIMEOUT = 10.0
DEFAULT_BUDGET = 120.0


def _load_checks() -> list:
    """The library's check coroutines, or an exception if it is not installed."""
    from holehe.core import get_functions, import_submodules

    return get_functions(import_submodules("holehe.modules"))


def _site(entry: dict) -> tuple[str, str]:
    domain = str(entry.get("domain") or "").strip().casefold()
    name = str(entry.get("name") or domain).strip()
    return name, domain


class HoleheSource(Source):
    """[holehe] Accounts registered to an email address, site by site."""

    meta = SourceMeta(
        name="holehe",
        label="Email registration checks (holehe)",
        accepts=frozenset({Kind.EMAIL}),
        produces=frozenset({Kind.ACCOUNT}),
        basis=Basis.PLATFORM,
        cost=Cost.QUOTA,
        rate=RateLimit(per_minute=1, concurrency=1),  # one call fans out to ~120 sites
        cache_ttl=3600,
        citation="https://github.com/megadose/holehe",
    )

    def __init__(
        self,
        *,
        loader=None,
        concurrency: int = DEFAULT_CONCURRENCY,
        timeout: float = DEFAULT_TIMEOUT,
        budget: float = DEFAULT_BUDGET,
    ) -> None:
        self._loader = loader or _load_checks
        self.concurrency = max(1, concurrency)
        self.timeout = timeout
        self.budget = budget

    def enabled(self, env) -> tuple[bool, str]:
        if str(env.get("EDITH_HOLEHE", "")).strip().casefold() not in TRUE:
            return False, "set EDITH_HOLEHE=1 to run registration checks (slow, and sites block)"
        try:
            self._loader()
        except Exception:
            return False, "holehe is not installed (pip install holehe)"
        return True, ""

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        try:
            checks = self._loader()
        except Exception as exc:
            return ctx.result(complete=False, stats={"reason": f"holehe unavailable: {type(exc).__name__}"})

        semaphore = asyncio.Semaphore(self.concurrency)
        results: list[tuple[str, list]] = []

        async def one(fn):
            out: list = []
            async with semaphore:
                try:
                    await asyncio.wait_for(fn(subject.value, client, out), self.timeout * 2)
                except Exception:
                    return (getattr(fn, "__module__", "?").rsplit(".", 1)[-1], [])
            return (getattr(fn, "__module__", "?").rsplit(".", 1)[-1], out)

        async with httpx.AsyncClient(
            timeout=self.timeout, follow_redirects=True, headers={"user-agent": USER_AGENT}
        ) as client:
            try:
                results = await asyncio.wait_for(
                    asyncio.gather(*(one(fn) for fn in checks)), self.budget
                )
            except asyncio.TimeoutError:
                return ctx.result(
                    complete=False,
                    stats={"reason": "time budget spent", "checks": len(checks)},
                )

        checked = found = limited = 0
        for _site_name, entries in results:
            for entry in entries:
                checked += 1
                if not entry.get("exists") or entry.get("rateLimit"):
                    limited += 1 if entry.get("rateLimit") else 0
                    continue
                name, domain = _site(entry)
                if not domain:
                    continue
                try:
                    account = ctx.entity(Kind.ACCOUNT, f"{domain}:{subject.value}", site=name)
                except ValueError:
                    continue
                ctx.claim(
                    subject, Predicate.HAS_ACCOUNT, account,
                    basis=Basis.PLATFORM, match=Match.EXACT,
                    url=f"https://{domain}/",
                    raw=f"{name} says this address is registered ({entry.get('method', 'register')})",
                )
                found += 1

        return ctx.result(
            stats={"checks": len(checks), "answered": checked, "found": found, "rate_limited": limited},
        )
