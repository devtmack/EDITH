import httpx
import pytest

from edith_engine.model import Basis, Entity, Kind, Match, Predicate
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.sources.base import RateLimiter, SourceContext
from edith_engine.sources.github import GitHubEmailSource, GitHubUsernameSource

COMMITS = {
    "total_count": 2,
    "items": [
        {
            "html_url": "https://github.com/acme/site/commit/abc",
            "author": {"login": "devtmack"},
            "commit": {"author": {"name": "Mack", "email": "a@b.co", "date": "2026-12-01T10:00:00Z"}},
        },
        {
            "html_url": "https://github.com/acme/site/commit/def",
            "author": None,
            "commit": {"author": {"name": "Unlinked Person", "email": "a@b.co", "date": "2026-12-02T10:00:00Z"}},
        },
    ],
}

PROFILE = {
    "login": "devtmack",
    "html_url": "https://github.com/devtmack",
    "name": "Tyler Mack",
    "bio": "builder",
    "company": "Mack Desk",
    "location": "Richmond, VA",
    "blog": "https://mackdesk.com",
    "avatar_url": "https://avatars.githubusercontent.com/u/1",
    "twitter_username": "devtmack",
    "email": "tyler@example.com",
    "followers": 3,
    "public_repos": 9,
    "created_at": "2026-01-01T00:00:00Z",
}


def client(routes: dict[str, httpx.Response]) -> SafeClient:
    async def resolver(host, port):
        return ["93.184.216.34"]

    def handler(request):
        for prefix, response in routes.items():
            if request.url.path.startswith(prefix):
                return response
        return httpx.Response(404)

    return SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(handler), resolver=resolver))


def ctx_for(source, http):
    return SourceContext(source=source.meta, http=http, secrets={},
                  limiter=RateLimiter(per_minute=60000))


async def test_verified_commit_email_links_the_account():
    http = client({"/search/commits": httpx.Response(200, json=COMMITS), "/users/": httpx.Response(200, json=PROFILE)})
    source = GitHubEmailSource()
    subject = Entity(kind=Kind.EMAIL, value="a@b.co")
    ctx = ctx_for(source, http)
    result = await source.run(subject, ctx)

    accounts = [
        c for c in result.claims
        if c.predicate is Predicate.HAS_ACCOUNT and c.subject_id == subject.id
    ]
    assert len(accounts) == 1
    assert accounts[0].basis is Basis.PLATFORM, "GitHub verified the address, so this is platform-observed"
    assert result.stats["unlinked_commits"] == 1

    account = next(e for e in result.entities if e.kind is Kind.ACCOUNT)
    assert account.value == "github.com:devtmack"


async def test_profile_fields_hang_off_the_account_not_the_email():
    http = client({"/search/commits": httpx.Response(200, json=COMMITS), "/users/": httpx.Response(200, json=PROFILE)})
    source = GitHubEmailSource()
    subject = Entity(kind=Kind.EMAIL, value="a@b.co")
    ctx = ctx_for(source, http)
    result = await source.run(subject, ctx)

    account = next(e for e in result.entities if e.kind is Kind.ACCOUNT)
    on_account = [c for c in result.claims if c.subject_id == account.id]
    predicates = {c.predicate for c in on_account}
    assert Predicate.HAS_NAME in predicates
    assert Predicate.HAS_AVATAR in predicates
    assert Predicate.WORKS_AT in predicates
    assert Predicate.LOCATED_IN in predicates
    assert Predicate.COMMITTED_AT in predicates
    assert Predicate.HAS_EMAIL in predicates, "a published profile email is a handle -> email path"

    names = {c.value for c in on_account if c.predicate is Predicate.HAS_NAME}
    assert any(c.object_id for c in on_account if c.predicate is Predicate.HAS_NAME)
    assert account.attrs["followers"] == 3

    # the git author name is a self-published fact, not a platform assertion
    git_name = [c for c in on_account if c.object_id and c.predicate is Predicate.HAS_NAME]
    assert all(c.basis is Basis.SELF for c in git_name)


async def test_rate_limit_is_reported_not_silently_empty():
    http = client({"/search/commits": httpx.Response(403, json={"message": "rate limit"})})
    result = await GitHubEmailSource().run(
        Entity(kind=Kind.EMAIL, value="a@b.co"), ctx_for(GitHubEmailSource(), http)
    )
    assert result.complete is False
    assert result.stats["status"] == 403
    assert result.claims == []


async def test_no_commits_is_a_clean_empty_result():
    http = client({"/search/commits": httpx.Response(200, json={"total_count": 0, "items": []})})
    result = await GitHubEmailSource().run(
        Entity(kind=Kind.EMAIL, value="a@b.co"), ctx_for(GitHubEmailSource(), http)
    )
    assert result.claims == []
    assert result.complete is True


async def test_username_resolves_to_a_github_account():
    http = client({"/users/": httpx.Response(200, json=PROFILE)})
    source = GitHubUsernameSource()
    subject = Entity(kind=Kind.USERNAME, value="devtmack")
    result = await source.run(subject, ctx_for(source, http))

    account_claim = next(c for c in result.claims if c.predicate is Predicate.HAS_ACCOUNT)
    assert account_claim.subject_id == subject.id
    assert account_claim.basis is Basis.PLATFORM
    assert result.stats["found"] is True


async def test_missing_github_user_is_not_an_error():
    http = client({"/users/": httpx.Response(404)})
    result = await GitHubUsernameSource().run(
        Entity(kind=Kind.USERNAME, value="nobody"), ctx_for(GitHubUsernameSource(), http)
    )
    assert result.claims == []
    assert result.complete is True
    assert result.stats["found"] is False


# The live events feed returns payload.commits empty; the real commit objects
# live behind /repositories/{id} -> /repos/{full_name}/commits.
EVENTS = [
    {"type": "PushEvent", "payload": {"repository_id": 55832243, "ref": "refs/heads/main",
                                       "push_id": 1, "head": "abc", "before": "def"}},
    {"type": "PushEvent", "payload": {"repository_id": 55832243, "ref": "refs/heads/other",
                                       "push_id": 2, "head": "111", "before": "222"}},
    {"type": "WatchEvent", "payload": {}},
]

REPO = {"full_name": "devtmack/site"}

REPO_COMMITS = [
    {"sha": "aaa", "commit": {"author": {"name": "Tyler", "email": "tyler@example.com"}}},
    {"sha": "bbb", "commit": {"author": {"name": "Tyler", "email": "12345+devtmack@users.noreply.github.com"}}},
    {"sha": "ccc", "commit": {"author": {"name": "Tyler", "email": "tyler@example.com"}}},
]


async def test_a_username_yields_its_commit_email():
    async def resolver(host, port):
        return ["93.184.216.34"]

    def handler(request):
        path = request.url.path
        if path.endswith("/events/public"):
            return httpx.Response(200, json=EVENTS)
        if path.startswith("/repositories/"):
            return httpx.Response(200, json=REPO)
        if path.endswith("/commits"):
            return httpx.Response(200, json=REPO_COMMITS)
        return httpx.Response(200, json=PROFILE)

    http = SafeClient(
        transport=PinnedTransport(inner=httpx.MockTransport(handler), resolver=resolver)
    )
    source = GitHubUsernameSource()
    result = await source.run(Entity(kind=Kind.USERNAME, value="devtmack"), ctx_for(source, http))

    emails = [e.value for e in result.entities if e.kind is Kind.EMAIL]
    assert emails == ["tyler@example.com"], "noreply relays are not a reachable address"
    claim = next(c for c in result.claims if c.predicate is Predicate.HAS_EMAIL)
    assert claim.basis is Basis.SELF and claim.match is Match.EXACT
    assert result.stats["commit_emails"] == 1
