import pytest

from edith_engine.leads import username_candidates


def test_candidates_are_ordered_and_deduped():
    out = username_candidates("John Doe")
    assert out[0] == "johndoe"
    assert "john.doe" in out and "jdoe" in out
    assert len(out) == len(set(out))


def test_single_name_gives_one_candidate():
    assert username_candidates("Cher") == ["cher"]


def test_punctuation_and_extra_spaces_do_not_matter():
    assert username_candidates("  John   Q. Doe ")[0] == "johndoe"


def test_empty_name_gives_nothing():
    assert username_candidates("   ") == []


def test_limit_is_respected():
    assert len(username_candidates("John Doe", limit=3)) == 3


async def test_an_email_seed_suggests_its_local_part():
    from edith_engine.model import Entity, Kind
    from edith_engine.net import PinnedTransport, SafeClient
    from edith_engine.sources.base import RateLimiter, SourceContext
    from edith_engine.sources.leads import EmailLeadsSource

    import httpx

    class Dummy:
        async def aclose(self):
            return None

    ctx = SourceContext(
        source=EmailLeadsSource.meta,
        http=SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(lambda r: httpx.Response(500)),
                                                  resolver=lambda h, p: _resolver(h, p))),
        limiter=RateLimiter(per_minute=60000),
    )
    result = await EmailLeadsSource().run(Entity(kind=Kind.EMAIL, value="John.Doe+tag@example.com"), ctx)
    values = [s["value"] for s in result.stats["suggestions"]]
    assert values == ["john.doe", "johndoe"]
    assert result.claims == []


async def _resolver(host, port):
    return ["93.184.216.34"]
