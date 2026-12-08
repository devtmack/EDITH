"""Guess an email from a handle, then check whether it exists.

This is the lawful approximation of a handle -> email jump. It is honest about what it is:
a *guess* that the address exists, not evidence that it belongs to the person. The
verification step only proves the mailbox has a Gravatar profile; it cannot prove the
handle's owner controls it.

So the claim is `Basis.INFERRED` and `Match.HANDLE`: a lead worth trying, scored well below
anything a source actually observed. Nothing here is ever merged into a person without a
human `yes`.
"""

from __future__ import annotations

import hashlib

from ..model import Basis, Entity, Kind, Match, Predicate
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult

GRAVATAR = "https://api.gravatar.com/v3/profiles/{hash}"
DOMAINS = ("gmail.com", "outlook.com", "yahoo.com", "icloud.com", "proton.me")


def candidates(username: str, domains: tuple[str, ...] = DOMAINS) -> list[str]:
    """The common mailbox shapes for a handle, in likelihood order."""
    handle = str(username or "").strip().lstrip("@").casefold()
    if not handle or " " in handle:
        return []
    out: list[str] = []
    for domain in domains:
        address = f"{handle}@{domain}"
        if address not in out:
            out.append(address)
    return out


def gravatar_hash(address: str) -> str:
    return hashlib.sha256(address.strip().casefold().encode()).hexdigest()


class EmailGuessSource(Source):
    """[guess] Mailboxes a handle probably owns, kept only if they exist."""

    meta = SourceMeta(
        name="email_guess",
        label="Guessed mailboxes (existence-checked)",
        accepts=frozenset({Kind.USERNAME}),
        produces=frozenset({Kind.EMAIL}),
        basis=Basis.INFERRED,
        cost=Cost.QUOTA,
        rate=RateLimit(per_minute=60, concurrency=3),
        cache_ttl=86400,
        citation="Gravatar profile existence, gravatar.com",
    )

    def __init__(self, domains: tuple[str, ...] = DOMAINS) -> None:
        self.domains = domains

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        tried = confirmed = 0
        for address in candidates(subject.value, self.domains):
            tried += 1
            response = await ctx.fetch(GRAVATAR.format(hash=gravatar_hash(address)))
            if response.status_code == 404:
                continue
            if response.status_code != 200:
                return ctx.result(
                    complete=False,
                    stats={"tried": tried, "confirmed": confirmed, "status": response.status_code},
                )
            try:
                mailbox = ctx.entity(Kind.EMAIL, address)
            except ValueError:
                continue
            ctx.claim(
                subject, Predicate.HAS_EMAIL, mailbox,
                basis=Basis.INFERRED, match=Match.HANDLE,
                url="https://gravatar.com/",
                raw=f"guessed from the handle; a Gravatar profile exists for {address}",
            )
            confirmed += 1
        return ctx.result(stats={"tried": tried, "confirmed": confirmed})
