import httpx
import pytest

from edith_engine.model import Basis, Entity, Kind, Predicate
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.sources.base import RateLimiter, SourceContext
from edith_engine.sources.website import WebsiteSource
from edith_engine.sources.xposedornot import XposedOrNotSource, breach_names


def client_for(response: httpx.Response) -> SafeClient:
    async def resolver(host, port):
        return ["93.184.216.34"]

    def handler(_request):
        # fresh object per call: a retried request reads the body again
        return httpx.Response(
            response.status_code, headers=dict(response.headers), content=response.content
        )

    return SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(handler), resolver=resolver))


async def _noop(seconds):
    return None


def ctx_for(source, http):
    return SourceContext(source=source.meta, http=http, secrets={}, sleep=_noop,
                  limiter=RateLimiter(per_minute=60000))


# --- breach metadata ---------------------------------------------------------

def test_breach_names_handles_every_shape_the_api_has_returned():
    assert breach_names({"Breaches": [["Adobe", "LinkedIn"]]}) == ["Adobe", "LinkedIn"]
    assert breach_names({"breaches": [{"name": "Dropbox"}]}) == ["Dropbox"]
    assert breach_names(["Adobe"]) == ["Adobe"]
    assert breach_names({"Breaches": []}) == []
    assert breach_names(None) == []
    assert breach_names({"Breaches": [["", None, 3]]}) == []


async def test_breaches_become_nodes_not_records():
    source = XposedOrNotSource()
    subject = Entity(kind=Kind.EMAIL, value="a@b.co")
    result = await source.run(
        subject, ctx_for(source, client_for(httpx.Response(200, json={"Breaches": [["Adobe", "LinkedIn"]]})))
    )

    claims = [c for c in result.claims if c.predicate is Predicate.APPEARED_IN_BREACH]
    assert len(claims) == 2
    assert all(c.basis is Basis.THIRD_PARTY for c in claims)
    breaches = sorted(e.value for e in result.entities if e.kind is Kind.BREACH)
    assert breaches == ["adobe", "linkedin"]
    # metadata only: a breach entity carries a name and nothing that looks like contents
    assert all(set(e.attrs) == set() for e in result.entities if e.kind is Kind.BREACH)


async def test_no_breaches_is_not_an_error():
    source = XposedOrNotSource()
    result = await source.run(
        Entity(kind=Kind.EMAIL, value="a@b.co"), ctx_for(source, client_for(httpx.Response(404)))
    )
    assert result.claims == []
    assert result.complete is True


async def test_quota_exhaustion_is_reported():
    source = XposedOrNotSource()
    result = await source.run(
        Entity(kind=Kind.EMAIL, value="a@b.co"), ctx_for(source, client_for(httpx.Response(429)))
    )
    assert result.complete is False
    assert result.stats["status"] == 429


# --- website / JSON-LD -------------------------------------------------------

PAGE = """<!doctype html><html><head>
<title>Tyler Mack — portfolio</title>
<meta property="og:description" content="Student and builder">
<link rel="me" href="https://github.com/devtmack">
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"Person",
 "name":"Tyler Mack",
 "description":"builder",
 "jobTitle":"Student",
 "worksFor":{"@type":"Organization","name":"Mack Desk"},
 "alumniOf":{"@type":"CollegeOrUniversity","name":"James Madison University"},
 "address":{"@type":"PostalAddress","addressLocality":"Harrisonburg","addressRegion":"VA","addressCountry":"US"},
 "sameAs":["https://github.com/devtmack","https://x.com/devtmack"]}
</script>
<script>var tracking = 1;</script>
</head><body>hi</body></html>"""


async def test_json_ld_person_becomes_claims():
    source = WebsiteSource()
    subject = Entity(kind=Kind.URL, value="https://mackdesk.com")
    result = await source.run(subject, ctx_for(source, client_for(httpx.Response(200, text=PAGE))))

    by_pred = {}
    for c in result.claims:
        by_pred.setdefault(c.predicate, []).append(c)

    assert by_pred[Predicate.HAS_NAME][0].object_id
    assert by_pred[Predicate.WORKS_AT][0].object_id
    assert by_pred[Predicate.STUDIES_AT][0].object_id, "alumniOf -> the school that was found by hand before"
    assert by_pred[Predicate.LOCATED_IN][0].object_id
    assert all(c.basis is Basis.SELF for c in result.claims)

    orgs = {e.value for e in result.entities if e.kind is Kind.ORGANIZATION}
    assert "james madison university" in orgs
    location = next(e for e in result.entities if e.kind is Kind.LOCATION)
    assert "harrisonburg" in location.value

    assert subject.attrs["title"].startswith("Tyler Mack")


async def test_same_as_and_rel_me_become_accounts_without_duplicates():
    source = WebsiteSource()
    subject = Entity(kind=Kind.URL, value="https://mackdesk.com")
    result = await source.run(subject, ctx_for(source, client_for(httpx.Response(200, text=PAGE))))

    accounts = sorted(e.value for e in result.entities if e.kind is Kind.ACCOUNT)
    assert accounts == ["github.com:devtmack", "x.com:devtmack"], "rel=me duplicates sameAs; one node"
    account_claims = [c for c in result.claims if c.predicate is Predicate.HAS_ACCOUNT]
    assert len(account_claims) == 2
    # the same account named twice on one page is one claim with two observations
    assert sorted(c.observations for c in account_claims) == [1, 2]


async def test_a_domain_seed_fetches_the_homepage():
    source = WebsiteSource()
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["host"] = request.headers.get("host")
        return httpx.Response(200, text="<html></html>")

    async def resolver(host, port):
        return ["93.184.216.34"]

    http = SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(handler), resolver=resolver))
    await source.run(Entity(kind=Kind.DOMAIN, value="example.com"), ctx_for(source, http))
    assert seen["host"] == "example.com"
    assert seen["url"].endswith("/")


async def test_missing_page_is_empty_not_broken():
    source = WebsiteSource()
    result = await source.run(
        Entity(kind=Kind.URL, value="https://nope.example"),
        ctx_for(source, client_for(httpx.Response(404))),
    )
    assert result.claims == []
    assert result.complete is True


async def test_server_error_is_reported():
    source = WebsiteSource()
    result = await source.run(
        Entity(kind=Kind.URL, value="https://broken.example"),
        ctx_for(source, client_for(httpx.Response(503))),
    )
    assert result.complete is False


def _fresh(response):
    """A retried request reads the body again, so hand back a new object each time."""
    def handler(_request):
        return httpx.Response(
            response.status_code, headers=dict(response.headers), content=response.content
        )
    return handler
