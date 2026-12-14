"""GitHub: the strongest free email-to-account link that exists.

GitHub only attaches a commit to an account when the account has that address
verified, so "this email authored commits as this login" is the platform itself
asserting the link — not us guessing from a shared handle. That is why the
account claim is rated `platform_observed` rather than `inferred`.

A commit whose author is not attached to any account (the person committed with
an address no account holds, or used a private relay) is deliberately *not*
turned into an account claim. It is still useful as a name and a date, but it
does not prove an identity.
"""

from __future__ import annotations

from urllib.parse import quote

from ..model import Basis, Entity, Kind, Match, Predicate
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult

API = "https://api.github.com"
MAX_ACCOUNTS_TO_ENRICH = 5
# Each PushEvent costs two calls: resolve the repository_id, then fetch its commits.
# The unauthenticated ceiling is 60/hour, so this keeps one prolific account from
# burning the whole budget on a single handle.
MAX_REPOS_TO_RESOLVE = 20


def headers(ctx: SourceContext) -> dict[str, str]:
    """Unauthenticated works at 10 searches/min; a token only raises the ceiling."""
    out = {
        "accept": "application/vnd.github+json",
        "x-github-api-version": "2022-11-28",
    }
    token = ctx.secrets.get("GITHUB_TOKEN") or ""
    if token:
        out["authorization"] = f"Bearer {token}"
    return out


def profile_claims(ctx: SourceContext, account: Entity, user: dict) -> None:
    """Turn a /users/{login} payload into claims about the account, not the person."""
    url = (user.get("html_url") or "").strip()

    def entity_claim(predicate: Predicate, kind: Kind, value: str, note: str = "") -> None:
        try:
            target = ctx.entity(kind, value)
        except ValueError:
            return
        ctx.claim(account, predicate, target, basis=Basis.SELF, url=url, raw=note)

    name = (user.get("name") or "").strip()
    if name:
        entity_claim(Predicate.HAS_NAME, Kind.NAME, name, "GitHub profile name")

    bio = (user.get("bio") or "").strip()
    if bio:
        ctx.claim(account, Predicate.HAS_BIO, bio, basis=Basis.SELF, url=url)

    company = (user.get("company") or "").strip().lstrip("@").strip()
    if company:
        entity_claim(Predicate.WORKS_AT, Kind.ORGANIZATION, company, "GitHub profile company")

    location = (user.get("location") or "").strip()
    if location:
        entity_claim(Predicate.LOCATED_IN, Kind.LOCATION, location, "GitHub profile location")

    blog = (user.get("blog") or "").strip()
    if blog:
        entity_claim(Predicate.HAS_URL, Kind.URL, blog, "GitHub profile website")

    avatar = (user.get("avatar_url") or "").strip()
    if avatar:
        entity_claim(Predicate.HAS_AVATAR, Kind.AVATAR, avatar, "GitHub avatar")

    # The public profile email is one of the few open paths from a handle to an
    # address, and the account owner chose to publish it.
    public_email = (user.get("email") or "").strip()
    if public_email:
        entity_claim(Predicate.HAS_EMAIL, Kind.EMAIL, public_email, "GitHub profile public email")

    twitter = (user.get("twitter_username") or "").strip()
    if twitter:
        entity_claim(
            Predicate.HAS_ACCOUNT, Kind.ACCOUNT, f"twitter.com:{twitter}",
            "GitHub profile twitter_username",
        )

    account.attrs.update(
        {
            "followers": user.get("followers"),
            "public_repos": user.get("public_repos"),
            "created_at": user.get("created_at"),
            "site": "github",
        }
    )


async def commit_emails(ctx: SourceContext, account: Entity, events: object) -> int:
    """Author addresses from the account's recent public push events.

    The events feed returns `payload.commits` empty; the real commit objects live behind
    `/repositories/{repository_id}` → `/repos/{full_name}/commits`. We resolve each
    PushEvent's repository_id to its full_name, fetch the commit list, and read author
    emails from there. These are the addresses someone typed into git config, so they are
    self-published (`Basis.SELF`) and `Match.EXACT`. GitHub's noreply relays are skipped:
    they identify the account but are not an address anyone can be reached at.
    """
    if not isinstance(events, list):
        return 0
    found = 0
    seen: set[str] = set()
    resolved: set[int] = set()
    for event in events:
        if len(resolved) >= MAX_REPOS_TO_RESOLVE:
            break
        if not isinstance(event, dict) or event.get("type") != "PushEvent":
            continue
        payload = event.get("payload") or {}
        repo_id = payload.get("repository_id")
        if not isinstance(repo_id, int) or repo_id in resolved:
            continue
        resolved.add(repo_id)

        repo_resp = await ctx.fetch(f"{API}/repositories/{repo_id}", headers=headers(ctx))
        if repo_resp.status_code != 200:
            continue
        full_name = (repo_resp.json().get("full_name") or "").strip()
        if not full_name:
            continue

        commits_resp = await ctx.fetch(
            f"{API}/repos/{quote(full_name)}/commits?per_page=100", headers=headers(ctx)
        )
        if commits_resp.status_code != 200:
            continue
        for commit in commits_resp.json() or []:
            if not isinstance(commit, dict):
                continue
            author = commit.get("commit", {}).get("author") or commit.get("author") or {}
            email = str((author or {}).get("email") or "").strip()
            if not email or email in seen or email.casefold().endswith("@users.noreply.github.com"):
                continue
            seen.add(email)
            try:
                target = ctx.entity(Kind.EMAIL, email)
            except ValueError:
                continue
            ctx.claim(
                account, Predicate.HAS_EMAIL, target,
                basis=Basis.SELF, match=Match.EXACT,
                url=f"https://github.com/{account.value.split(':', 1)[-1]}",
                raw=f"commit author email on {account.value.split(':', 1)[-1]}",
            )
            found += 1
    return found


class GitHubEmailSource(Source):
    """[GitHub] Accounts that have committed with this email address."""

    meta = SourceMeta(
        name="github_email",
        label="GitHub commits by email",
        accepts=frozenset({Kind.EMAIL}),
        produces=frozenset({Kind.ACCOUNT, Kind.NAME, Kind.AVATAR, Kind.LOCATION, Kind.ORGANIZATION, Kind.URL}),
        basis=Basis.PLATFORM,
        cost=Cost.QUOTA,
        rate=RateLimit(per_minute=10, concurrency=1),
        citation="https://docs.github.com/en/rest/search",
    )

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        query = quote(f"author-email:{subject.value}")
        response = await ctx.fetch(
            f"{API}/search/commits?q={query}&per_page=100", headers=headers(ctx)
        )
        if response.status_code in (403, 429):
            return ctx.result(
                complete=False,
                stats={"status": response.status_code, "reason": "rate limited or forbidden"},
            )
        if response.status_code == 422:  # GitHub rejects some query shapes
            return ctx.result(stats={"total": 0, "status": 422})
        response.raise_for_status()

        payload = response.json()
        items = payload.get("items") or []
        accounts: dict[str, Entity] = {}
        unlinked = 0

        for item in items[:100]:
            commit = item.get("commit") or {}
            author = (commit.get("author") or {})
            login = ((item.get("author") or {}).get("login") or "").strip()
            name = (author.get("name") or "").strip()
            date = (author.get("date") or "").strip()
            html_url = (item.get("html_url") or "").strip()

            if not login:
                unlinked += 1  # a name and a date, but no account: not an identity claim
                continue

            account = ctx.entity(Kind.ACCOUNT, f"github.com:{login}")
            accounts.setdefault(account.id, account)
            ctx.claim(
                subject, Predicate.HAS_ACCOUNT, account,
                basis=Basis.PLATFORM, url=html_url,
                raw=f"commit authored by {login} <{subject.value}>",
            )
            if name:
                ctx.claim(
                    account, Predicate.HAS_NAME, ctx.entity(Kind.NAME, name),
                    basis=Basis.SELF, url=html_url, raw="git author name",
                )
            if date:
                ctx.claim(account, Predicate.COMMITTED_AT, date, basis=Basis.SELF, url=html_url)

        for account in list(accounts.values())[:MAX_ACCOUNTS_TO_ENRICH]:
            login = account.value.split(":", 1)[1]
            profile = await ctx.fetch(f"{API}/users/{login}", headers=headers(ctx))
            if profile.status_code == 200:
                profile_claims(ctx, account, profile.json())

        return ctx.result(
            stats={
                "commits": len(items),
                "accounts": len(accounts),
                "unlinked_commits": unlinked,
            }
        )


class GitHubUsernameSource(Source):
    """[GitHub] The profile behind a username."""

    meta = SourceMeta(
        name="github_username",
        label="GitHub profile",
        accepts=frozenset({Kind.USERNAME}),
        produces=frozenset({Kind.ACCOUNT, Kind.NAME, Kind.AVATAR, Kind.LOCATION, Kind.ORGANIZATION, Kind.URL}),
        basis=Basis.PLATFORM,
        cost=Cost.QUOTA,
        rate=RateLimit(per_minute=10, concurrency=1),
        citation="https://docs.github.com/en/rest/users",
    )

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        response = await ctx.fetch(f"{API}/users/{quote(subject.value)}", headers=headers(ctx))
        if response.status_code == 404:
            return ctx.result(stats={"found": False})
        if response.status_code in (403, 429):
            return ctx.result(complete=False, stats={"status": response.status_code})
        response.raise_for_status()

        account = ctx.entity(Kind.ACCOUNT, f"github.com:{subject.value}")
        ctx.claim(
            subject, Predicate.HAS_ACCOUNT, account,
            basis=Basis.PLATFORM, match=Match.HANDLE,
            url=f"https://github.com/{subject.value}",
            raw="an account with this handle exists (existence, not identity)",
        )
        user = response.json()
        profile_claims(ctx, account, user)

        # The handle -> email path: profile + events feed, then one resolve + one commit
        # fetch per distinct repository in the feed. Public data, no key needed.
        login = subject.value
        events = await ctx.fetch(
            f"{API}/users/{quote(login)}/events/public?per_page=100", headers=headers(ctx)
        )
        commits = await commit_emails(ctx, account, events.json()) if events.status_code == 200 else 0

        return ctx.result(stats={"found": True, "commit_emails": commits})
