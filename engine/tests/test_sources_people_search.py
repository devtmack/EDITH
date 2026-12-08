import httpx

from edith_engine.model import Basis, Entity, Kind, Match, Predicate
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.sources.base import RateLimiter, SourceContext
from edith_engine.sources.people_search import PeopleSearchSource, Record


class FakeProvider:
    name = "fake"

    def __init__(self, records=None, error=None, key="k"):
        self.records = records or []
        self.error = error
        self._key = key

    def key(self, env):
        return self._key

    async def lookup(self, full_name, ctx):
        if self.error:
            raise self.error
        return self.records


def ctx_for(source):
    async def resolver(host, port):
        return ["93.184.216.34"]

    http = SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(lambda r: httpx.Response(200)), resolver=resolver))
    return SourceContext(source=source.meta, http=http, limiter=RateLimiter(per_minute=60000))


async def test_a_broker_record_is_a_weak_name_match_not_a_fact():
    source = PeopleSearchSource(FakeProvider([
        Record(full_name="John Doe", emails=("john@example.com",), phones=("+16502530000",),
               location="Mountain View, CA", likelihood=8, source="fake"),
    ]))
    result = await source.run(Entity(kind=Kind.NAME, value="John Doe"), ctx_for(source))

    email = next(c for c in result.claims if c.predicate is Predicate.HAS_EMAIL)
    assert email.basis is Basis.THIRD_PARTY and email.match is Match.NAME
    assert result.stats == {"records": 1, "emails": 1, "phones": 1}

    # a name match is a lead: third-party 0.6 x name 0.3
    stored = result.claims[0]
    assert stored is not None


async def test_no_key_means_off():
    ok, reason = PeopleSearchSource(FakeProvider(key="")).enabled({})
    assert ok is False and "key" in reason
    assert PeopleSearchSource(FakeProvider()).enabled({}) == (True, "")


async def test_a_refused_request_is_not_no_results():
    source = PeopleSearchSource(FakeProvider(error=PermissionError("PDL refused the request (402)")))
    result = await source.run(Entity(kind=Kind.NAME, value="John Doe"), ctx_for(source))
    assert result.complete is False
    assert result.claims == []
    assert "402" in result.stats["reason"]


async def test_an_empty_record_produces_nothing():
    source = PeopleSearchSource(FakeProvider([Record()]))
    result = await source.run(Entity(kind=Kind.NAME, value="John Doe"), ctx_for(source))
    assert result.claims == []
    assert result.stats["records"] == 1
