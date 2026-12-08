import httpx
import pytest

from edith_engine.model import Basis, Entity, Kind, Predicate
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.sources.base import RateLimiter, SourceContext
from edith_engine.sources.username_sweep import (
    BitbucketSource,
    CratesIoSource,
    DevToSource,
    DockerHubSource,
    GitLabSource,
    HackerNewsSource,
    KeybaseSource,
    NpmSource,
    RedditSource,
)


def client_for(host: str, response: httpx.Response) -> SafeClient:
    async def resolver(h, port):
        return ["93.184.216.34"]

    def handler(request):
        if request.headers.get("host") != host:
            return httpx.Response(404)
        return httpx.Response(
            response.status_code, headers=dict(response.headers), content=response.content
        )

    return SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(handler), resolver=resolver))


async def _noop(seconds):
    return None


def ctx_for(source, http):
    return SourceContext(source=source.meta, http=http, secrets={}, sleep=_noop,
                  limiter=RateLimiter(per_minute=60000))


async def test_gitlab_found():
    payload = [{"name": "Tyler Mack", "bio": "hi", "avatar_url": "https://g/x.png",
                "web_url": "https://gitlab.com/devtmack", "location": "Richmond, VA"}]
    source = GitLabSource()
    subject = Entity(kind=Kind.USERNAME, value="devtmack")
    result = await source.run(subject, ctx_for(source, client_for("gitlab.com", httpx.Response(200, json=payload))))

    assert result.stats["found"] is True
    account_claim = next(c for c in result.claims if c.predicate is Predicate.HAS_ACCOUNT)
    assert account_claim.basis is Basis.PLATFORM
    account = next(e for e in result.entities if e.kind is Kind.ACCOUNT)
    assert account.value == "gitlab.com:devtmack"

    on_account = {c.predicate for c in result.claims if c.subject_id == account.id}
    assert Predicate.HAS_NAME in on_account
    assert Predicate.LOCATED_IN in on_account


async def test_gitlab_empty_list_means_no_account():
    source = GitLabSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="nobody"),
        ctx_for(source, client_for("gitlab.com", httpx.Response(200, json=[]))),
    )
    assert result.claims == []
    assert result.stats["found"] is False


async def test_reddit_found_uses_the_profile_display_name():
    payload = {
        "data": {
            "name": "devtmack",
            "icon_img": "https://reddit.com/a.png",
            "subreddit": {"title": "Mack", "public_description": "builds things"},
        }
    }
    source = RedditSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="devtmack"),
        ctx_for(source, client_for("www.reddit.com", httpx.Response(200, json=payload))),
    )
    assert result.stats["found"] is True
    account = next(e for e in result.entities if e.kind is Kind.ACCOUNT)
    names = [c for c in result.claims if c.subject_id == account.id and c.predicate is Predicate.HAS_NAME]
    assert names and names[0].object_id


async def test_hackernews_null_payload_means_missing():
    source = HackerNewsSource()
    missing = await source.run(
        Entity(kind=Kind.USERNAME, value="nobody"),
        ctx_for(source, client_for("hacker-news.firebaseio.com", httpx.Response(200, json=None))),
    )
    assert missing.claims == []

    found = await source.run(
        Entity(kind=Kind.USERNAME, value="pg"),
        ctx_for(source, client_for(
            "hacker-news.firebaseio.com",
            httpx.Response(200, json={"id": "pg", "about": "<p>I make &amp; break things</p>"}),
        )),
    )
    assert found.stats["found"] is True
    bio = next(c for c in found.claims if c.predicate is Predicate.HAS_BIO)
    assert "<p>" not in bio.value


async def test_npm_uses_maintainer_search_and_links_the_account():
    source = NpmSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="sindresorhus"),
        ctx_for(source, client_for(
            "registry.npmjs.org",
            httpx.Response(200, json={"objects": [{"package": {"name": "ansi-styles"}}], "total": 1}),
        )),
    )
    assert result.stats["found"] is True
    assert any(c.predicate is Predicate.HAS_ACCOUNT for c in result.claims)


async def test_npm_with_no_packages_is_not_found():
    source = NpmSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="nobody-98765"),
        ctx_for(source, client_for("registry.npmjs.org", httpx.Response(200, json={"objects": [], "total": 0}))),
    )
    assert result.claims == []
    assert result.stats["found"] is False


def test_reddit_is_disabled_with_a_reason_rather_than_failing_every_run():
    ok, reason = RedditSource().enabled({})
    assert ok is False and "403" in reason


async def test_blocked_platform_is_reported_not_hidden():
    source = GitLabSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="devtmack"),
        ctx_for(source, client_for("gitlab.com", httpx.Response(429))),
    )
    assert result.complete is False
    assert result.stats["status"] == 429
    assert result.claims == []


async def test_devto_profile_becomes_claims():
    payload = {"username": "sindresorhus", "name": "Sindre Sorhus",
               "profile_image": "https://media2.dev.to/x.jpg",
               "website_url": "https://sindresorhus.com", "location": "", "summary": ""}
    source = DevToSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="sindresorhus"),
        ctx_for(source, client_for("dev.to", httpx.Response(200, json=payload))),
    )
    assert result.stats["found"] is True
    account = next(e for e in result.entities if e.kind is Kind.ACCOUNT)
    predicates = {c.predicate for c in result.claims if c.subject_id == account.id}
    assert Predicate.HAS_NAME in predicates and Predicate.HAS_AVATAR in predicates


async def test_keybase_200_with_an_error_code_is_not_found():
    invalid = {"status": {"code": 100, "desc": "invalid name"}, "them": None}
    source = KeybaseSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="nobody"),
        ctx_for(source, client_for("keybase.io", httpx.Response(200, json=invalid))),
    )
    assert result.claims == []
    assert result.stats["found"] is False


async def test_keybase_profile_carries_a_self_declared_name_and_place():
    payload = {
        "status": {"code": 0, "name": "OK"},
        "them": {
            "basics": {"username": "sindresorhus"},
            "profile": {"full_name": "Sindre Sorhus", "location": "Thailand", "bio": "Open-Sourcerer"},
            "pictures": {"primary": {"url": "https://s3.amazonaws.com/x.jpg"}},
        },
    }
    source = KeybaseSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="sindresorhus"),
        ctx_for(source, client_for("keybase.io", httpx.Response(200, json=payload))),
    )
    account = next(e for e in result.entities if e.kind is Kind.ACCOUNT)
    claims = [c for c in result.claims if c.subject_id == account.id]
    assert {c.predicate for c in claims} >= {Predicate.HAS_NAME, Predicate.LOCATED_IN, Predicate.HAS_BIO}
    assert any(c.basis is Basis.SELF for c in claims)


async def test_dockerhub_links_the_account_even_with_no_profile_fields():
    source = DockerHubSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="sindresorhus"),
        ctx_for(source, client_for("hub.docker.com", httpx.Response(200, json={"username": "sindresorhus", "full_name": ""}))),
    )
    assert result.stats["found"] is True
    assert any(c.predicate is Predicate.HAS_ACCOUNT for c in result.claims)


async def test_cratesio_user_links_back_to_the_github_profile():
    payload = {"user": {"id": 1, "login": "example-dev", "name": None,
                        "avatar": "https://avatars.githubusercontent.com/u/1?v=4",
                        "url": "https://github.com/example-dev"}}
    source = CratesIoSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="example-dev"),
        ctx_for(source, client_for("crates.io", httpx.Response(200, json=payload))),
    )
    assert result.stats["found"] is True
    account = next(e for e in result.entities if e.kind is Kind.ACCOUNT)
    assert account.value == "crates.io:example-dev"
    predicates = {c.predicate for c in result.claims if c.subject_id == account.id}
    assert Predicate.HAS_URL in predicates and Predicate.HAS_AVATAR in predicates
    assert Predicate.HAS_NAME not in predicates  # name was null


async def test_cratesio_404_is_not_found():
    source = CratesIoSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="nobody-98765"),
        ctx_for(source, client_for("crates.io", httpx.Response(404, json={"errors": [{"detail": "Not Found"}]}))),
    )
    assert result.claims == []
    assert result.stats["found"] is False
    assert result.complete is True


async def test_cratesio_403_is_couldnt_check_not_missing():
    source = CratesIoSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="example-dev"),
        ctx_for(source, client_for("crates.io", httpx.Response(403))),
    )
    assert result.complete is False
    assert result.claims == []


async def test_bitbucket_workspace_becomes_an_account_with_name_and_avatar():
    payload = {"type": "workspace", "slug": "example-team", "name": "Example Team",
               "links": {"avatar": {"href": "https://bitbucket.org/workspaces/example-team/avatar/"}}}
    source = BitbucketSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="example-team"),
        ctx_for(source, client_for("api.bitbucket.org", httpx.Response(200, json=payload))),
    )
    assert result.stats["found"] is True
    account = next(e for e in result.entities if e.kind is Kind.ACCOUNT)
    assert account.value == "bitbucket.org:example-team"
    claims = [c for c in result.claims if c.subject_id == account.id]
    assert {c.predicate for c in claims} >= {Predicate.HAS_NAME, Predicate.HAS_AVATAR}
    assert all(c.basis is Basis.SELF for c in claims)


async def test_bitbucket_404_is_not_found():
    missing = {"type": "error", "error": {"message": "No workspace with identifier 'nobody-98765'."}}
    source = BitbucketSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="nobody-98765"),
        ctx_for(source, client_for("api.bitbucket.org", httpx.Response(404, json=missing))),
    )
    assert result.claims == []
    assert result.stats["found"] is False


async def test_bitbucket_error_body_on_200_is_not_an_account():
    source = BitbucketSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="nobody-98765"),
        ctx_for(source, client_for("api.bitbucket.org", httpx.Response(200, json={"type": "error"}))),
    )
    assert result.claims == []
    assert result.stats["found"] is False
