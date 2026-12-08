"""Suggested next searches. Produces no findings — only options for the human."""

from __future__ import annotations

from ..leads import username_candidates
from ..model import Entity, Kind
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult


class NameLeadsSource(Source):
    """[leads] Plausible usernames for a full name. Never evidence."""

    meta = SourceMeta(
        name="name_leads",
        label="Suggested usernames",
        accepts=frozenset({Kind.NAME}),
        produces=frozenset(),
        basis=None,  # asserts nothing; the suggestions are not claims
        cost=Cost.LOCAL,
        rate=RateLimit(per_minute=6000, concurrency=1),
        cache_ttl=0,
        citation="username permutation heuristics",
    )

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        return ctx.result(
            stats={
                "suggestions": [
                    {"kind": Kind.USERNAME.value, "value": handle, "reason": "from the name"}
                    for handle in username_candidates(subject.display or subject.value)
                ]
            }
        )


class EmailLeadsSource(Source):
    """[leads] The local part of an email is a likely handle. Never evidence."""

    meta = SourceMeta(
        name="email_leads",
        label="Suggested usernames from an email",
        accepts=frozenset({Kind.EMAIL}),
        produces=frozenset(),
        basis=None,
        cost=Cost.LOCAL,
        rate=RateLimit(per_minute=6000, concurrency=1),
        cache_ttl=0,
        citation="local-part heuristics",
    )

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        local = subject.value.split("@", 1)[0].split("+", 1)[0]
        candidates = []
        for value in (local, local.replace(".", ""), local.replace("_", "")):
            if len(value) >= 3 and value not in candidates:
                candidates.append(value)
        return ctx.result(
            stats={
                "suggestions": [
                    {"kind": Kind.USERNAME.value, "value": value, "reason": "from the email local part"}
                    for value in candidates
                ]
            }
        )
