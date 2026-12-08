"""GitHub: accounts whose profile name is exactly this name.

A name identifies a person, not an account, and plenty of people share one. So
this source only ever says "an account with this exact display name exists":
`Basis.THIRD_PARTY` (GitHub's search index asserts it, not the subject) and
`Match.NAME` (a display name is never an exact identifier). The engine scores
that combination below `possible` on its own, and nothing here links two
accounts to each other or to a person — a common name yields several weak,
separate leads, never one merged identity.

GitHub's `fullname:` search is fuzzy, so every hit's profile is fetched and kept
only when its name equals the subject after the same canonicalisation the engine
uses for `Kind.NAME` (NFKC, collapsed whitespace, casefold). Near misses are
dropped, not downgraded. The logins that do match go in `stats["suggestions"]`
as usernames worth searching next: leads for the human, not claims.
"""

from __future__ import annotations

from urllib.parse import quote

from ..model import Basis, Entity, InvalidEntity, Kind, Match, Predicate, canonicalize
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult
from .github import API, headers, profile_claims

MAX_CANDIDATES = 6  # search hits whose profiles are fetched; each is a paced request
# A GITHUB_TOKEN raises the search limit from 10/min and makes this much faster.


def same_name(profile_name: str, subject: Entity) -> bool:
    """Exact match after canonicalisation; an empty or invalid name never matches."""
    try:
        return canonicalize(Kind.NAME, profile_name) == subject.value
    except InvalidEntity:
        return False


class GitHubNameSource(Source):
    """[GitHub] Accounts whose profile name is exactly this name. Weak by design."""

    meta = SourceMeta(
        name="github_name",
        label="GitHub accounts by exact name",
        accepts=frozenset({Kind.NAME}),
        produces=frozenset({Kind.ACCOUNT, Kind.NAME, Kind.AVATAR, Kind.LOCATION, Kind.ORGANIZATION, Kind.URL}),
        basis=Basis.THIRD_PARTY,
        cost=Cost.QUOTA,
        rate=RateLimit(per_minute=10, concurrency=1),
        citation="https://docs.github.com/en/rest/search/search#search-users",
    )

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        name = " ".join((subject.display or subject.value).replace('"', " ").split())
        query = quote(f'fullname:"{name}" type:user')
        response = await ctx.fetch(
            f"{API}/search/users?q={query}&per_page={MAX_CANDIDATES}", headers=headers(ctx)
        )
        if response.status_code in (403, 429):
            return ctx.result(
                complete=False,
                stats={"status": response.status_code, "reason": "rate limited or forbidden"},
            )
        if response.status_code == 422:  # GitHub rejects some query shapes
            return ctx.result(stats={"total": 0, "matched": 0, "status": 422})
        response.raise_for_status()

        payload = response.json()
        total = int(payload.get("total_count") or 0)
        logins = [
            (item.get("login") or "").strip()
            for item in (payload.get("items") or [])[:MAX_CANDIDATES]
        ]
        logins = [login for login in logins if login]

        matched: list[str] = []
        unchecked = 0
        for login in logins:
            profile = await ctx.fetch(f"{API}/users/{quote(login)}", headers=headers(ctx))
            if profile.status_code == 404:
                continue  # deleted between search and fetch
            if profile.status_code != 200:
                unchecked += 1
                continue
            user = profile.json()
            if not same_name(user.get("name") or "", subject):
                continue  # fuzzy search hit, not this name

            account = ctx.entity(Kind.ACCOUNT, f"github.com:{login}")
            ctx.claim(
                subject, Predicate.HAS_ACCOUNT, account,
                basis=Basis.THIRD_PARTY, match=Match.NAME,
                url=(user.get("html_url") or f"https://github.com/{login}"),
                raw=f"GitHub profile name is {user.get('name')!r} (a shared name, not an identity)",
            )
            profile_claims(ctx, account, user)
            matched.append(login)

        # Hits past the cap, or profiles we could not read, may hold a match. Only
        # call the run incomplete when that gap could pass for "nobody has this name".
        not_checked = unchecked + max(0, total - len(logins))
        complete = bool(matched) or not_checked == 0
        if len(matched) > 1:
            ctx.note(f"{len(matched)} GitHub accounts share this exact name; treat each as a separate lead")
        if not_checked:
            ctx.note(f"{not_checked} GitHub search hits were not checked")

        return ctx.result(
            complete=complete,
            stats={
                "total": total,
                "checked": len(logins) - unchecked,
                "matched": len(matched),
                "ambiguous": len(matched) > 1,
                "suggestions": [
                    {"kind": Kind.USERNAME.value, "value": login,
                     "reason": "GitHub account with this exact name"}
                    for login in matched
                ],
            },
        )
