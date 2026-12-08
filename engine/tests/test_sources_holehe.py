import asyncio

import httpx

from edith_engine.model import Basis, Entity, Kind, Match, Predicate
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.sources.base import RateLimiter, SourceContext
from edith_engine.sources.holehe import HoleheSource


def loader_with(*fns):
    def loader():
        return list(fns)

    return loader


async def hit(email, client, out):
    out.append({"name": "Adobe", "domain": "adobe.com", "exists": True,
                "rateLimit": False, "method": "register"})


async def miss(email, client, out):
    out.append({"name": "Nope", "domain": "nope.example", "exists": False,
                "rateLimit": False, "method": "register"})


async def limited(email, client, out):
    out.append({"name": "Rate", "domain": "rate.example", "exists": False,
                "rateLimit": True, "method": "register"})


async def boom(email, client, out):
    raise RuntimeError("site changed")


def ctx_for(source):
    async def resolver(host, port):
        return ["93.184.216.34"]

    http = SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(lambda r: httpx.Response(200)), resolver=resolver))
    return SourceContext(source=source.meta, http=http, limiter=RateLimiter(per_minute=60000))


async def test_a_registered_address_becomes_an_exact_account_claim():
    source = HoleheSource(loader=loader_with(hit, miss, limited, boom))
    result = await source.run(Entity(kind=Kind.EMAIL, value="a@b.co"), ctx_for(source))

    assert [e.value for e in result.entities if e.kind is Kind.ACCOUNT] == ["adobe.com:a@b.co"]
    claim = next(c for c in result.claims if c.predicate is Predicate.HAS_ACCOUNT)
    assert claim.basis is Basis.PLATFORM and claim.match is Match.EXACT
    assert result.stats == {"checks": 4, "answered": 3, "found": 1, "rate_limited": 1}


async def test_a_failing_check_is_not_counted_as_absent():
    source = HoleheSource(loader=loader_with(boom))
    result = await source.run(Entity(kind=Kind.EMAIL, value="a@b.co"), ctx_for(source))
    assert result.complete is True, "one broken check must not fail the source"
    assert result.claims == []
    assert result.stats["answered"] == 0


async def test_the_time_budget_ends_it_cleanly():
    async def slow(email, client, out):
        await asyncio.sleep(5)

    source = HoleheSource(loader=loader_with(slow), budget=0.1)
    result = await source.run(Entity(kind=Kind.EMAIL, value="a@b.co"), ctx_for(source))
    assert result.complete is False
    assert "budget" in result.stats["reason"]


def test_it_runs_by_default_and_can_be_turned_off():
    source = HoleheSource(loader=loader_with(hit))
    assert source.enabled({}) == (True, "")
    ok, reason = source.enabled({"EDITH_HOLEHE": "0"})
    assert ok is False and "EDITH_HOLEHE=0" in reason


def test_missing_library_is_reported():
    def broken():
        raise ImportError("no holehe")

    ok, reason = HoleheSource(loader=broken).enabled({})
    assert ok is False and "not installed" in reason
