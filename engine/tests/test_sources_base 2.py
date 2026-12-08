import asyncio

import httpx
import pytest

from edith_engine.model import Basis, Entity, Kind, Predicate
from edith_engine.net import SafeClient, PinnedTransport
from edith_engine.sources.base import (
    RateLimiter,
    Budget,
    BudgetExceeded,
    Cost,
    RateLimit,
    RateLimiter,
    Source,
    SourceContext,
    SourceMeta,
)


async def public_resolver(host, port):
    return ["93.184.216.34"]


def make_source(**meta):
    base = dict(
        name="demo",
        label="Demo",
        accepts=frozenset({Kind.EMAIL}),
        produces=frozenset({Kind.ACCOUNT}),
        basis=Basis.PLATFORM,
    )
    base.update(meta)
    return SourceMeta(**base)


class DemoSource(Source):
    meta = make_source()

    async def run(self, subject, ctx):
        account = ctx.entity(Kind.ACCOUNT, "github.com:demo", site="github")
        ctx.claim(subject, Predicate.HAS_ACCOUNT, account, url="https://github.com/demo")
        ctx.claim(subject, Predicate.HAS_BIO, "hello", basis=Basis.SELF)
        return ctx.result(stats={"found": 1})


async def test_source_builds_entities_and_claims():
    ctx = SourceContext(source=make_source(), http=SafeClient(transport=PinnedTransport(resolver=public_resolver)))
    subject = Entity(kind=Kind.EMAIL, value="a@b.co")
    result = await DemoSource().run(subject, ctx)

    assert len(result.entities) == 1
    account = result.entities[0]
    assert account.kind is Kind.ACCOUNT and account.value == "github.com:demo"

    claims = result.deduped_claims()
    assert len(claims) == 2
    has_account = next(c for c in claims if c.predicate is Predicate.HAS_ACCOUNT)
    assert has_account.object_id == account.id
    assert has_account.source.id == "demo"
    assert has_account.basis is Basis.PLATFORM

    has_bio = next(c for c in claims if c.predicate is Predicate.HAS_BIO)
    assert has_bio.value == "hello"
    assert has_bio.basis is Basis.SELF


async def test_budget_is_a_hard_ceiling():
    budget = Budget(max_requests=2)
    ctx = SourceContext(
        source=make_source(),
        http=SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(lambda r: httpx.Response(200, text="ok")),
                                                   resolver=public_resolver)),
        budget=budget,
        limiter=RateLimiter(per_minute=60000),
    )
    await ctx.fetch("https://example.com/1")
    await ctx.fetch("https://example.com/2")
    with pytest.raises(BudgetExceeded):
        await ctx.fetch("https://example.com/3")
    assert budget.used == 2


async def test_rate_limiter_spaces_calls():
    slept = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    clock = [100.0]
    limiter = RateLimiter(per_minute=600, clock=lambda: clock[0], sleep=fake_sleep)  # 0.1s interval
    await limiter.acquire()
    clock[0] += 0.02
    await limiter.acquire()
    assert slept and 0.07 < slept[-1] <= 0.1


def test_disabled_sources_report_missing_secrets():
    meta = make_source(requires=("DEMO_KEY",))
    src = DemoSource()
    src.meta = meta
    assert src.enabled({}) == (False, "missing DEMO_KEY")
    assert src.enabled({"DEMO_KEY": "x"}) == (True, "")


def test_metadata_defaults():
    meta = make_source()
    assert meta.cost is Cost.FREE
    assert meta.rate == RateLimit()
    assert meta.reliability == 1.0
