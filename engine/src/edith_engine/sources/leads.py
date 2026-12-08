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
