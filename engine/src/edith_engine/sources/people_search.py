"""Licensed people-search: name in, contact details out.

This is the lawful half of what a commercial service does. It is **not** a handle lookup:
PDL and Whitepages key on a name, a phone, an address or a LinkedIn URL. A handle reaches
this source only through the name a profile published, which makes the chain
`account -> name -> broker`, and a name match is weak evidence by this engine's own rules
(`Match.NAME`, or `Match.NAME_PLACE` when the city agrees).

That weakness is the honest shape of it. A broker result here is a **lead**: it says these
contact details belong to someone with this name near this place. It never merges into a
person without a human `yes` or an exact identifier.

Providers are key-gated and off without them. PDL is implemented; the parse is written
against its documented v5 response. It has not been exercised against a live key, so treat
the first real run as a test.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Protocol

from ..model import Basis, Entity, Kind, Match, Predicate
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult

PDL_URL = "https://api.peopledatalabs.com/v5/person/enrich"
TRUE = {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Record:
    """One person record from a broker, reduced to what we may claim."""

    full_name: str = ""
    emails: tuple[str, ...] = ()
    phones: tuple[str, ...] = ()
    location: str = ""
    likelihood: int = 0
    source: str = ""


class Provider(Protocol):
    name: str

    def key(self, env) -> str: ...

    async def lookup(self, full_name: str, ctx: SourceContext) -> list[Record]: ...


class PDLProvider:
    """People Data Labs person enrichment (v5)."""

    name = "pdl"

    def key(self, env) -> str:
        return str(env.get("PDL_API_KEY") or "").strip()

    async def lookup(self, full_name: str, ctx: SourceContext) -> list[Record]:
        key = self.key(ctx.secrets)
        response = await ctx.fetch(
            PDL_URL,
            method="POST",
            json={"name": full_name, "min_likelihood": 6},
            headers={"x-api-key": key, "accept": "application/json"},
            max_bytes=1_000_000,
        )
        if response.status_code == 404:
            return []
        if response.status_code in (401, 402, 403, 429):
            raise PermissionError(f"PDL refused the request ({response.status_code})")
        if response.status_code != 200:
            raise RuntimeError(f"PDL answered {response.status_code}")
        payload = response.json()
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            return []

        def strings(key: str, inner: str) -> tuple[str, ...]:
            values = []
            for item in data.get(key) or []:
                value = item.get(inner) if isinstance(item, dict) else None
                if isinstance(value, str) and value.strip():
                    values.append(value.strip())
            return tuple(values)

        return [
            Record(
                full_name=str(data.get("full_name") or ""),
                emails=strings("emails", "address"),
                phones=strings("phone_numbers", "number"),
                location=str(data.get("location_name") or ""),
                likelihood=int(data.get("likelihood") or 0),
                source=self.name,
            )
        ]


class PeopleSearchSource(Source):
    """[people search] Contact details for a name, from a licensed provider."""

    meta = SourceMeta(
        name="people_search",
        label="Licensed people search",
        accepts=frozenset({Kind.NAME}),
        produces=frozenset({Kind.EMAIL, Kind.PHONE, Kind.LOCATION, Kind.NAME}),
        basis=Basis.THIRD_PARTY,
        cost=Cost.PAID,
        rate=RateLimit(per_minute=6, concurrency=1),
        cache_ttl=86400,  # every match is billed
        citation="https://docs.peopledatalabs.com/",
    )

    def __init__(self, provider: Provider | None = None) -> None:
        self.provider = provider or PDLProvider()

    def enabled(self, env) -> tuple[bool, str]:
        if not self.provider.key(env):
            variable = "PDL_API_KEY"
            return False, f"no licensed provider key ({variable})"
        return True, ""

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        name = subject.display or subject.value
        try:
            records = await self.provider.lookup(name, ctx)
        except PermissionError as exc:
            return ctx.result(complete=False, stats={"reason": str(exc)})
        except Exception as exc:
            return ctx.result(complete=False, stats={"reason": type(exc).__name__})

        emails = phones = 0
        for record in records:
            for address in record.emails:
                try:
                    target = ctx.entity(Kind.EMAIL, address)
                except ValueError:
                    continue
                ctx.claim(
                    subject, Predicate.HAS_EMAIL, target,
                    basis=Basis.THIRD_PARTY, match=Match.NAME,
                    url="https://www.peopledatalabs.com/", raw=f"{record.source} record, name match",
                )
                emails += 1
            for number in record.phones:
                try:
                    target = ctx.entity(Kind.PHONE, number, region=ctx.region)
                except ValueError:
                    continue
                ctx.claim(
                    subject, Predicate.HAS_PHONE, target,
                    basis=Basis.THIRD_PARTY, match=Match.NAME,
                    url="https://www.peopledatalabs.com/", raw=f"{record.source} record, name match",
                )
                phones += 1
            if record.location:
                try:
                    place = ctx.entity(Kind.LOCATION, record.location)
                except ValueError:
                    place = None
                if place is not None:
                    ctx.claim(subject, Predicate.LOCATED_IN, place,
                              basis=Basis.THIRD_PARTY, match=Match.NAME,
                              url="https://www.peopledatalabs.com/", raw="broker record location")

        return ctx.result(stats={"records": len(records), "emails": emails, "phones": phones})
