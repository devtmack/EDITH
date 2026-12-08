"""Gravatar: an email address's public profile, keyed by a hash of the address.

High signal for almost no work: the profile is authoritative (the address owner
confirmed it), and it often carries a name, a location, a job, a homepage and a
list of *verified* accounts — which are the best kind of pivot, because the other
platform has confirmed the link rather than us inferring it.
"""

from __future__ import annotations

import hashlib
from urllib.parse import quote

from ..model import Basis, Entity, Kind, Predicate
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult

API = "https://api.gravatar.com/v3/profiles/{hash}"


def email_hash(email: str) -> str:
    return hashlib.sha256(email.strip().casefold().encode()).hexdigest()


class GravatarSource(Source):
    """[Gravatar] The public profile behind an email address."""

    meta = SourceMeta(
        name="gravatar",
        label="Gravatar profile",
        accepts=frozenset({Kind.EMAIL, Kind.USERNAME}),
        produces=frozenset({Kind.NAME, Kind.LOCATION, Kind.AVATAR, Kind.URL, Kind.ACCOUNT, Kind.ORGANIZATION}),
        basis=Basis.PLATFORM,
        cost=Cost.FREE,
        rate=RateLimit(per_minute=60, concurrency=2),
        citation="https://docs.gravatar.com/api/profiles/",
    )

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        # v3 accepts an email hash or a Gravatar username, whichever we have.
        if subject.kind is Kind.USERNAME:
            identifier = quote(subject.value)
        else:
            identifier = email_hash(subject.value)
        url = API.format(hash=identifier)
        response = await ctx.fetch(url)
        if response.status_code == 404:  # no Gravatar profile for this address
            return ctx.result(stats={"found": False, "status": 404})
        if response.status_code == 429:
            return ctx.result(complete=False, stats={"found": False, "status": 429})
        response.raise_for_status()
        profile = response.json()
        if not isinstance(profile, dict):
            return ctx.result(complete=False, stats={"reason": "unexpected payload"})

        display_name = (profile.get("display_name") or "").strip()
        if display_name:
            name = ctx.entity(Kind.NAME, display_name)
            ctx.claim(subject, Predicate.HAS_NAME, name, url=url)

        about = (profile.get("about_me") or "").strip()
        if about:
            ctx.claim(subject, Predicate.HAS_BIO, about, url=url)

        location = (profile.get("location") or "").strip()
        if location:
            ctx.claim(subject, Predicate.LOCATED_IN, ctx.entity(Kind.LOCATION, location), url=url)

        org = (profile.get("company") or "").strip()
        if org:
            ctx.claim(subject, Predicate.WORKS_AT, ctx.entity(Kind.ORGANIZATION, org), url=url)

        avatar = (profile.get("avatar_url") or "").strip()
        if avatar:
            ctx.claim(subject, Predicate.HAS_AVATAR, ctx.entity(Kind.AVATAR, avatar), url=url)

        profile_url = (profile.get("profile_url") or "").strip()
        if profile_url:
            ctx.claim(subject, Predicate.HAS_URL, ctx.entity(Kind.URL, profile_url), url=url)

        # `verified_accounts` are the prize: the service proved the link.
        for account in profile.get("verified_accounts") or []:
            if not isinstance(account, dict):
                continue
            link = (account.get("url") or "").strip()
            if not link:
                continue
            try:
                target = ctx.entity(Kind.ACCOUNT, link)
            except ValueError:
                target = ctx.entity(Kind.URL, link)
            ctx.claim(subject, Predicate.HAS_ACCOUNT, target, url=url, raw=str(account.get("service_label") or ""))

        return ctx.result(stats={"verified_accounts": len(profile.get("verified_accounts") or [])})
