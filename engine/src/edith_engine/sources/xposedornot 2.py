"""XposedOrNot: which breaches an address appears in, as metadata.

Names, not contents. This module never asks for passwords, hashes or records, and
it never stores them: a breach is a node with a name, and the claim says "this
address appeared in this breach". That is enough to establish that an address
was used somewhere, which is the useful pivot, without warehousing anyone's
credentials.

Free tier is ~25/hour and 100/day per IP, which is far tighter than a per-minute
limiter can express. The rate here is deliberately conservative; the real fix is
caching, not a faster limiter.
"""

from __future__ import annotations

from urllib.parse import quote

from ..model import Basis, Entity, Kind, Predicate
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult

API = "https://api.xposedornot.com/v1/breach-analytics"


def breach_names(payload: object) -> list[str]:
    """Pull breach names out of the several shapes the API has returned."""
    if isinstance(payload, list):
        items: list[object] = payload
    elif isinstance(payload, dict):
        items = payload.get("Breaches") or payload.get("breaches") or []  # type: ignore[assignment]
        if not isinstance(items, list):
            items = []
    else:
        return []

    found: set[str] = set()

    def add(value: object) -> None:
        if isinstance(value, str) and value.strip():
            found.add(value.strip())

    for item in items:
        if isinstance(item, str):
            add(item)
        elif isinstance(item, list):
            for entry in item:
                add(entry)
        elif isinstance(item, dict):
            add(item.get("breach") or item.get("name") or item.get("title"))

    return sorted(found)


class XposedOrNotSource(Source):
    """[XposedOrNot] Breach names for an email address."""

    meta = SourceMeta(
        name="xposedornot",
        label="Breach metadata (XposedOrNot)",
        accepts=frozenset({Kind.EMAIL}),
        produces=frozenset({Kind.BREACH}),
        basis=Basis.THIRD_PARTY,
        cost=Cost.QUOTA,
        rate=RateLimit(per_minute=1, concurrency=1),
        citation="https://xposedornot.com/api_doc",
    )

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        url = f"{API}?email={quote(subject.value)}"
        response = await ctx.fetch(url)

        if response.status_code in (404, 204):
            return ctx.result(stats={"breaches": 0, "found": False})
        if response.status_code == 429:
            return ctx.result(complete=False, stats={"status": 429, "reason": "daily quota"})
        if response.status_code != 200:
            return ctx.result(complete=False, stats={"status": response.status_code})
        try:
            payload = response.json()
        except ValueError:
            return ctx.result(complete=False, stats={"reason": "not JSON"})

        names = breach_names(payload)
        for name in names:
            try:
                breach = ctx.entity(Kind.BREACH, name)
            except ValueError:
                continue
            ctx.claim(
                subject, Predicate.APPEARED_IN_BREACH, breach,
                url=url, raw=f"breach catalogue lists {subject.value} in {name}",
            )

        return ctx.result(stats={"breaches": len(names), "found": bool(names)})
