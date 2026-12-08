import httpx
import pytest

from edith_engine.model import Kind
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.sources.base import Budget, RateLimiter, SourceContext, SourceMeta

def ctx_for(responses, *, retries=2, budget=None):
    calls = {"n": 0}

    def handler(request):
        response = responses[min(calls["n"], len(responses) - 1)]
        calls["n"] += 1
        return httpx.Response(
            response.status_code, headers=dict(response.headers), content=response.content
        )

    async def resolver(host, port):
        return ["93.184.216.34"]

    slept: list[float] = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    meta = SourceMeta(
        name="flaky", label="flaky", accepts=frozenset({Kind.EMAIL}),
        produces=frozenset({Kind.USERNAME}), retries=retries, backoff=0.5,
    )
    http = SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(handler), resolver=resolver))
    ctx = SourceContext(source=meta, http=http, budget=budget, sleep=fake_sleep,
                  limiter=RateLimiter(per_minute=60000))
    return ctx, calls, slept


async def test_a_transient_failure_is_retried_then_succeeds():
    ctx, calls, slept = ctx_for([httpx.Response(500), httpx.Response(200, text="ok")])
    response = await ctx.fetch("https://example.com/x")
    assert response.status_code == 200
    assert calls["n"] == 2
    assert slept == [pytest.approx(0.5)]


async def test_backoff_doubles():
    ctx, calls, slept = ctx_for([httpx.Response(503), httpx.Response(503), httpx.Response(200)])
    await ctx.fetch("https://example.com/x")
    assert calls["n"] == 3
    assert slept == [pytest.approx(0.5), pytest.approx(1.0)]


async def test_retry_after_is_honoured_over_the_default():
    ctx, calls, slept = ctx_for(
        [httpx.Response(429, headers={"retry-after": "7"}), httpx.Response(200)]
    )
    await ctx.fetch("https://example.com/x")
    assert calls["n"] == 2
    assert slept == [pytest.approx(7.0)]


async def test_a_real_answer_is_not_retried():
    ctx, calls, slept = ctx_for([httpx.Response(404)])
    response = await ctx.fetch("https://example.com/x")
    assert response.status_code == 404
    assert calls["n"] == 1 and slept == []


async def test_exhausted_retries_return_the_last_answer_so_the_source_can_report_it():
    ctx, calls, slept = ctx_for([httpx.Response(429)])
    response = await ctx.fetch("https://example.com/x")
    assert response.status_code == 429
    assert calls["n"] == 3  # first try + 2 retries


async def test_no_retries_when_configured_off():
    ctx, calls, _ = ctx_for([httpx.Response(500)], retries=0)
    response = await ctx.fetch("https://example.com/x")
    assert response.status_code == 500 and calls["n"] == 1


async def test_every_attempt_spends_budget():
    budget = Budget(max_requests=10)
    ctx, calls, _ = ctx_for([httpx.Response(500), httpx.Response(200)], budget=budget)
    await ctx.fetch("https://example.com/x")
    assert calls["n"] == 2
    assert budget.used == 2
