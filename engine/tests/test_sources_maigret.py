import httpx
import pytest

from edith_engine.model import Basis, Entity, Kind, Match, Predicate
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.sources.base import RateLimiter, SourceContext
from edith_engine.sources.maigret import Hit, MaigretSource, Unavailable


class FakeBackend:
    def __init__(self, hits=None, error=None):
        self.hits = hits or []
        self.error = error

    async def search(self, username, top):
        if self.error:
            raise self.error
        return self.hits


def ctx_for(source):
    async def resolver(host, port):
        return ["93.184.216.34"]

    http = SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(lambda r: httpx.Response(200)), resolver=resolver))
    return SourceContext(source=source.meta, http=http, limiter=RateLimiter(per_minute=60000))


def hit(**over):
    base = dict(site="GitHub", url="https://github.com/foo", status=200,
                check_type="message", found=True,
                has_presence_markers=True, has_absence_markers=True)
    base.update(over)
    return Hit(**base)


async def test_only_positively_scored_hits_become_claims():
    source = MaigretSource(backend=FakeBackend([
        hit(data={"fullname": "Foo Bar"}),                          # strong: markers + a profile
        hit(site="Old", url="https://old.example/foo", check_type="status_code"),  # bare 2xx
        hit(site="Similar", url="https://s.example/foo", is_similar=True),         # lead only
        hit(site="Blocked", url="https://b.example/foo", status=429),              # unknown
        hit(site="Missing", url="https://m.example/foo", found=False),             # not found
    ]))
    subject = Entity(kind=Kind.USERNAME, value="foo")
    result = await source.run(subject, ctx_for(source))

    accounts = sorted(e.value for e in result.entities if e.kind is Kind.ACCOUNT)
    assert accounts == ["github.com:foo", "old.example:foo"], "only scored hits are written down"

    claims = {c.object_id: c for c in result.claims if c.predicate is Predicate.HAS_ACCOUNT}
    strong = next(c for c in claims.values() if c.source.reliability == 0.80)
    weak = next(c for c in claims.values() if c.source.reliability == 0.20)
    assert strong.basis is Basis.PLATFORM and strong.match is Match.EXACT
    assert weak.basis is Basis.THIRD_PARTY and weak.match is Match.HANDLE
    assert result.stats == {"checked": 5, "accounts": 2, "weak": 3}


async def test_both_markers_without_profile_data_is_presence_only():
    """archive.org and wikipedia match any handle; markers alone are not a profile."""
    source = MaigretSource(backend=FakeBackend([hit()]))  # both markers, no data
    result = await source.run(Entity(kind=Kind.USERNAME, value="foo"), ctx_for(source))
    claim = next(c for c in result.claims if c.predicate is Predicate.HAS_ACCOUNT)
    assert claim.source.reliability == 0.45
    assert claim.basis is Basis.THIRD_PARTY and claim.match is Match.HANDLE


async def test_profile_fields_become_claims_on_the_account():
    source = MaigretSource(backend=FakeBackend([
        hit(data={"fullname": "Foo Bar", "bio": "hello", "avatar": "https://cdn.example/a.png"}),
    ]))
    result = await source.run(Entity(kind=Kind.USERNAME, value="foo"), ctx_for(source))
    account = next(e for e in result.entities if e.kind is Kind.ACCOUNT)
    predicates = {c.predicate for c in result.claims if c.subject_id == account.id}
    assert {Predicate.HAS_NAME, Predicate.HAS_BIO, Predicate.HAS_AVATAR} <= predicates


async def test_an_unavailable_library_is_reported_not_treated_as_no_accounts():
    source = MaigretSource(backend=FakeBackend(error=Unavailable("maigret is not importable")))
    result = await source.run(Entity(kind=Kind.USERNAME, value="foo"), ctx_for(source))
    assert result.complete is False
    assert result.claims == []
    assert "maigret" in result.stats["reason"]


async def test_a_library_crash_is_not_found_negative_either():
    source = MaigretSource(backend=FakeBackend(error=RuntimeError("boom")))
    result = await source.run(Entity(kind=Kind.USERNAME, value="foo"), ctx_for(source))
    assert result.complete is False
    assert result.claims == []


async def test_it_is_disabled_with_a_reason_when_maigret_is_missing():
    class NoLibrary(FakeBackend):
        @staticmethod
        def available():
            return False

    ok, reason = MaigretSource(backend=NoLibrary()).enabled({})
    assert ok is False and "maigret" in reason


def test_the_sweep_is_opt_in_even_when_installed():
    source = MaigretSource(backend=FakeBackend())
    ok, reason = source.enabled({})
    assert ok is False and "EDITH_MAIGRET" in reason
    assert source.enabled({"EDITH_MAIGRET": "1"}) == (True, "")


async def test_a_profile_email_and_links_become_claims():
    source = MaigretSource(backend=FakeBackend([
        hit(data={"email": "foo@example.com"}, links=["https://foo.example/about"]),
    ]))
    result = await source.run(Entity(kind=Kind.USERNAME, value="foo"), ctx_for(source))

    account = next(e for e in result.entities if e.kind is Kind.ACCOUNT)
    claims = [c for c in result.claims if c.subject_id == account.id]
    email = next(c for c in claims if c.predicate is Predicate.HAS_EMAIL)
    assert email.basis is Basis.SELF and email.match is Match.EXACT
    assert any(c.predicate is Predicate.HAS_URL for c in claims), "the site link is how mailto is found"
