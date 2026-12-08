"""Username sweep across platforms that expose a real JSON API.

The classic username tools (maigret, sherlock) work by fetching profile HTML and
guessing existence from a status code or a substring. The catalog's own numbers
say how well that goes: maigret reports ~47% of its checks as weak-signal and 38%
as status-code-only. That is fine for generating candidates; it is not fine as
the thing you score identity on.

This module is the other half of the sweep: platforms whose API answers the
question directly, so "does this account exist" is a fact and the profile fields
(name, bio, avatar, location, links) come back structured. Scraping-based
coverage can be added later behind the same interface, with its confidence
capped accordingly.

Every platform is its own `Source`: its own rate limit, its own failure, its own
score. One timed-out site must not degrade the other eleven.
"""

from __future__ import annotations

import re

from ..model import Basis, Entity, Kind, Match, Predicate
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult

_USER_AGENT = {"accept": "application/json"}


class UsernamePlatform(Source):
    """Shared skeleton: one GET, one payload, one account."""

    platform: str = ""
    profile_template: str = "https://{platform}/{username}"
    request_headers: dict[str, str] = _USER_AGENT

    # --- per platform -----------------------------------------------------
    def url_for(self, username: str) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def parse(self, payload: object) -> dict[str, str] | None:  # pragma: no cover
        raise NotImplementedError

    def profile_url(self, username: str) -> str:
        return self.profile_template.format(platform=self.platform, username=username)

    # --- shared -----------------------------------------------------------
    def _emit(self, ctx: SourceContext, account: Entity, fields: dict[str, str], url: str) -> None:
        def link(predicate: Predicate, kind: Kind, raw: str) -> None:
            try:
                target = ctx.entity(kind, raw)
            except ValueError:
                return
            ctx.claim(account, predicate, target, basis=Basis.SELF, url=url)

        if name := fields.get("name"):
            link(Predicate.HAS_NAME, Kind.NAME, name)
        if bio := fields.get("bio"):
            ctx.claim(account, Predicate.HAS_BIO, bio, basis=Basis.SELF, url=url)
        if avatar := fields.get("avatar"):
            link(Predicate.HAS_AVATAR, Kind.AVATAR, avatar)
        if site := fields.get("url"):
            link(Predicate.HAS_URL, Kind.URL, site)
        if location := fields.get("location"):
            link(Predicate.LOCATED_IN, Kind.LOCATION, location)
        if company := fields.get("company"):
            link(Predicate.WORKS_AT, Kind.ORGANIZATION, company)

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        url = self.url_for(subject.value)
        response = await ctx.fetch(url, headers=self.request_headers)

        if response.status_code in (404, 410):
            return ctx.result(stats={"found": False})
        if response.status_code in (403, 429):
            return ctx.result(complete=False, stats={"found": False, "status": response.status_code})
        if response.status_code != 200:
            return ctx.result(complete=False, stats={"found": False, "status": response.status_code})
        try:
            payload = response.json()
        except ValueError:
            return ctx.result(complete=False, stats={"found": False, "reason": "not JSON"})

        fields = self.parse(payload)
        if fields is None:  # None means "no such account"; {} means "found, no fields"
            return ctx.result(stats={"found": False})

        account = ctx.entity(Kind.ACCOUNT, f"{self.platform}:{subject.value}", site=self.platform)
        ctx.claim(
            subject, Predicate.HAS_ACCOUNT, account,
            basis=Basis.PLATFORM, match=Match.HANDLE,
            url=self.profile_url(subject.value),
            raw="an account with this handle exists (existence, not identity)",
        )
        self._emit(ctx, account, fields, self.profile_url(subject.value))
        return ctx.result(stats={"found": True})


class GitLabSource(UsernamePlatform):
    """[GitLab] Public user profile."""

    platform = "gitlab.com"
    profile_template = "https://gitlab.com/{username}"
    meta = SourceMeta(
        name="gitlab_username",
        label="GitLab profile",
        accepts=frozenset({Kind.USERNAME}),
        produces=frozenset({Kind.ACCOUNT, Kind.NAME, Kind.AVATAR, Kind.URL, Kind.LOCATION}),
        basis=Basis.PLATFORM,
        cost=Cost.FREE,
        rate=RateLimit(per_minute=60, concurrency=2),
    )

    def url_for(self, username: str) -> str:
        return f"https://gitlab.com/api/v4/users?username={username}"

    def parse(self, payload: object) -> dict[str, str] | None:
        if not isinstance(payload, list) or not payload:
            return None
        user = payload[0]
        if not isinstance(user, dict):
            return None
        return {
            "name": user.get("name") or "",
            "bio": user.get("bio") or "",
            "avatar": user.get("avatar_url") or "",
            "url": user.get("web_url") or "",
            "location": user.get("location") or "",
        }


class RedditSource(UsernamePlatform):
    """[Reddit] Public profile."""

    platform = "reddit.com"
    profile_template = "https://www.reddit.com/user/{username}"
    meta = SourceMeta(
        name="reddit_username",
        label="Reddit profile",
        accepts=frozenset({Kind.USERNAME}),
        produces=frozenset({Kind.ACCOUNT, Kind.NAME, Kind.AVATAR}),
        basis=Basis.PLATFORM,
        cost=Cost.QUOTA,
        rate=RateLimit(per_minute=20, concurrency=1),
    )

    def enabled(self, env) -> tuple[bool, str]:
        # Verified 2026-12-08: every unauthenticated read returns 403, whatever the UA.
        return False, "Reddit rejects unauthenticated reads (403); needs OAuth, not implemented"

    def url_for(self, username: str) -> str:
        return f"https://www.reddit.com/user/{username}/about.json"

    def parse(self, payload: object) -> dict[str, str] | None:
        if not isinstance(payload, dict):
            return None
        data = payload.get("data")
        if not isinstance(data, dict) or not data.get("name"):
            return None
        subreddit = data.get("subreddit") or {}
        return {
            "name": subreddit.get("title") or "",
            "bio": subreddit.get("public_description") or data.get("description") or "",
            "avatar": data.get("icon_img") or "",
        }


class HackerNewsSource(UsernamePlatform):
    """[Hacker News] Public profile."""

    platform = "news.ycombinator.com"
    profile_template = "https://news.ycombinator.com/user?id={username}"
    meta = SourceMeta(
        name="hackernews_username",
        label="Hacker News profile",
        accepts=frozenset({Kind.USERNAME}),
        produces=frozenset({Kind.ACCOUNT, Kind.NAME}),
        basis=Basis.PLATFORM,
        cost=Cost.FREE,
        rate=RateLimit(per_minute=60, concurrency=2),
    )

    def url_for(self, username: str) -> str:
        return f"https://hacker-news.firebaseio.com/v0/user/{username}.json"

    def parse(self, payload: object) -> dict[str, str] | None:
        if not isinstance(payload, dict) or not payload.get("id"):
            return None
        about = payload.get("about") or ""
        return {"bio": _strip_tags(about)[:2000]}


class NpmSource(UsernamePlatform):
    """[npm] Public registry user."""

    platform = "www.npmjs.com"
    profile_template = "https://www.npmjs.com/~{username}"
    meta = SourceMeta(
        name="npm_username",
        label="npm profile",
        accepts=frozenset({Kind.USERNAME}),
        produces=frozenset({Kind.ACCOUNT, Kind.NAME}),
        basis=Basis.PLATFORM,
        cost=Cost.FREE,
        rate=RateLimit(per_minute=60, concurrency=2),
    )

    def url_for(self, username: str) -> str:
        # The org.couchdb.user endpoint requires auth now; maintainer search does not.
        return f"https://registry.npmjs.org/-/v1/search?text=maintainer:{username}&size=1"

    def parse(self, payload: object) -> dict[str, str] | None:
        if not isinstance(payload, dict):
            return None
        objects = payload.get("objects")
        if not isinstance(objects, list) or not objects:
            return None
        return {}


_TAG = re.compile(r"<[^>]+>")


def _strip_tags(text: str) -> str:
    return _TAG.sub(" ", text).replace("&quot;", '"').replace("&#x27;", "'").replace("&amp;", "&").strip()


class DevToSource(UsernamePlatform):
    """[dev.to] Public user profile."""

    platform = "dev.to"
    profile_template = "https://dev.to/{username}"
    meta = SourceMeta(
        name="devto_username",
        label="dev.to profile",
        accepts=frozenset({Kind.USERNAME}),
        produces=frozenset({Kind.ACCOUNT, Kind.NAME, Kind.AVATAR, Kind.URL, Kind.LOCATION}),
        basis=Basis.PLATFORM,
        cost=Cost.FREE,
        rate=RateLimit(per_minute=30, concurrency=2),
    )

    def url_for(self, username: str) -> str:
        return f"https://dev.to/api/users/by_username?url={username}"

    def parse(self, payload: object) -> dict[str, str] | None:
        if not isinstance(payload, dict) or not payload.get("username"):
            return None
        return {
            "name": payload.get("name") or "",
            "bio": payload.get("summary") or "",
            "avatar": payload.get("profile_image") or "",
            "url": payload.get("website_url") or "",
            "location": payload.get("location") or "",
        }


class KeybaseSource(UsernamePlatform):
    """[Keybase] Public profile, including a self-declared name and location."""

    platform = "keybase.io"
    profile_template = "https://keybase.io/{username}"
    meta = SourceMeta(
        name="keybase_username",
        label="Keybase profile",
        accepts=frozenset({Kind.USERNAME}),
        produces=frozenset({Kind.ACCOUNT, Kind.NAME, Kind.AVATAR, Kind.LOCATION}),
        basis=Basis.PLATFORM,
        cost=Cost.FREE,
        rate=RateLimit(per_minute=30, concurrency=2),
    )

    def url_for(self, username: str) -> str:
        return f"https://keybase.io/_/api/1.0/user/lookup.json?username={username}"

    def parse(self, payload: object) -> dict[str, str] | None:
        # Keybase answers 200 even for a name that does not exist; the status code decides.
        if not isinstance(payload, dict):
            return None
        status = payload.get("status") or {}
        if not isinstance(status, dict) or status.get("code") != 0:
            return None
        them = payload.get("them")
        if isinstance(them, list):
            them = them[0] if them else None
        if not isinstance(them, dict):
            return None
        profile = them.get("profile") or {}
        pictures = (them.get("pictures") or {}).get("primary") or {}
        return {
            "name": (profile.get("full_name") or "") if isinstance(profile, dict) else "",
            "bio": (profile.get("bio") or "") if isinstance(profile, dict) else "",
            "location": (profile.get("location") or "") if isinstance(profile, dict) else "",
            "avatar": pictures.get("url") or "" if isinstance(pictures, dict) else "",
        }


class DockerHubSource(UsernamePlatform):
    """[Docker Hub] Public user account (mostly existence; the profile fields are sparse)."""

    platform = "hub.docker.com"
    profile_template = "https://hub.docker.com/u/{username}"
    meta = SourceMeta(
        name="dockerhub_username",
        label="Docker Hub profile",
        accepts=frozenset({Kind.USERNAME}),
        produces=frozenset({Kind.ACCOUNT, Kind.NAME, Kind.LOCATION}),
        basis=Basis.PLATFORM,
        cost=Cost.FREE,
        rate=RateLimit(per_minute=30, concurrency=2),
    )

    def url_for(self, username: str) -> str:
        return f"https://hub.docker.com/v2/users/{username}/"

    def parse(self, payload: object) -> dict[str, str] | None:
        if not isinstance(payload, dict) or not payload.get("username"):
            return None
        return {
            "name": payload.get("full_name") or "",
            "location": payload.get("location") or "",
        }


class CratesIoSource(UsernamePlatform):
    """[crates.io] Rust registry user. Logins are GitHub logins, so the profile links back."""

    platform = "crates.io"
    profile_template = "https://crates.io/users/{username}"
    meta = SourceMeta(
        name="cratesio_username",
        label="crates.io profile",
        accepts=frozenset({Kind.USERNAME}),
        produces=frozenset({Kind.ACCOUNT, Kind.NAME, Kind.AVATAR, Kind.URL}),
        basis=Basis.PLATFORM,
        cost=Cost.FREE,
        # crates.io's crawler policy: at most one request a second, with a real User-Agent.
        rate=RateLimit(per_minute=60, concurrency=1),
    )

    def url_for(self, username: str) -> str:
        return f"https://crates.io/api/v1/users/{username}"

    def parse(self, payload: object) -> dict[str, str] | None:
        if not isinstance(payload, dict):
            return None
        user = payload.get("user")
        if not isinstance(user, dict) or not user.get("login"):
            return None
        return {
            "name": user.get("name") or "",
            "avatar": user.get("avatar") or "",
            "url": user.get("url") or "",
        }


class BitbucketSource(UsernamePlatform):
    """[Bitbucket] Workspace by slug. A personal workspace's slug is its owner's username."""

    platform = "bitbucket.org"
    profile_template = "https://bitbucket.org/{username}/"
    meta = SourceMeta(
        name="bitbucket_username",
        label="Bitbucket workspace",
        accepts=frozenset({Kind.USERNAME}),
        produces=frozenset({Kind.ACCOUNT, Kind.NAME, Kind.AVATAR}),
        basis=Basis.PLATFORM,
        cost=Cost.FREE,
        # Unauthenticated API reads are capped at 60 an hour.
        rate=RateLimit(per_minute=1, concurrency=1),
    )

    def url_for(self, username: str) -> str:
        return f"https://api.bitbucket.org/2.0/workspaces/{username}"

    def parse(self, payload: object) -> dict[str, str] | None:
        if not isinstance(payload, dict) or payload.get("type") != "workspace" or not payload.get("slug"):
            return None
        links = payload.get("links") or {}
        avatar = links.get("avatar") if isinstance(links, dict) else None
        return {
            "name": payload.get("name") or "",
            "avatar": (avatar.get("href") or "") if isinstance(avatar, dict) else "",
        }
