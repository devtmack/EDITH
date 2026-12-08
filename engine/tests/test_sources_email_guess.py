import httpx

from edith_engine.model import Basis, Entity, Kind, Match, Predicate
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.sources.base import RateLimiter, SourceContext
from edith_engine.sources.email_guess import EmailGuessSource, candidates, gravatar_hash


def ctx_for(source, handler):
    async def resolver(host, port):
        return ["93.184.216.34"]

    http = SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(handler), resolver=resolver))
    return SourceContext(source=source.meta, http=http, limiter=RateLimiter(per_minute=60000))


def test_candidates_are_deduped_and_handle_at_signs():
    assert candidates("@DevtMack")[:2] == ["devtmack@gmail.com", "devtmack@outlook.com"]
    assert candidates("") == []
    assert candidates("two words") == []


async def test_only_mailboxes_that_exist_become_leads():
    wanted = gravatar_hash("devtmack@gmail.com")

    def handler(request):
        if str(request.url).endswith(wanted):
            return httpx.Response(200, json={"display_name": "Dev"})
        return httpx.Response(404)

    source = EmailGuessSource()
    result = await source.run(Entity(kind=Kind.USERNAME, value="devtmack"), ctx_for(source, handler))

    assert [e.value for e in result.entities if e.kind is Kind.EMAIL] == ["devtmack@gmail.com"]
    claim = next(c for c in result.claims if c.predicate is Predicate.HAS_EMAIL)
    assert claim.basis is Basis.INFERRED and claim.match is Match.HANDLE
    assert result.stats == {"tried": 5, "confirmed": 1}


async def test_a_rate_limited_check_stops_cleanly():
    source = EmailGuessSource()
    result = await source.run(
        Entity(kind=Kind.USERNAME, value="devtmack"),
        ctx_for(source, lambda r: httpx.Response(429)),
    )
    assert result.complete is False
    assert result.claims == []
