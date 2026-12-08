import httpx
import pytest

from edith_engine.model import Basis, Entity, Kind, Predicate, Status
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.runner import RunConfig, Runner
from edith_engine.sources.base import RateLimit, Source, SourceContext, SourceMeta
from edith_engine.store.sqlite import SqliteStore


def client() -> SafeClient:
    async def resolver(host, port):
        return ["93.184.216.34"]

    return SafeClient(
        transport=PinnedTransport(inner=httpx.MockTransport(lambda r: httpx.Response(200, json={})), resolver=resolver)
    )


def meta(name, accepts, produces, basis=Basis.PLATFORM):
    return SourceMeta(
        name=name, label=name, accepts=frozenset({accepts}),
        produces=frozenset({produces}), basis=basis, rate=RateLimit(per_minute=6000),
    )


class EmailToUsername(Source):
    meta = meta("email_to_username", Kind.EMAIL, Kind.USERNAME)

    async def run(self, subject, ctx):
        u = ctx.entity(Kind.USERNAME, "devtmack")
        ctx.claim(subject, Predicate.HAS_ACCOUNT, u)
        return ctx.result()


class UsernameToAccount(Source):
    meta = meta("username_to_account", Kind.USERNAME, Kind.ACCOUNT, Basis.THIRD_PARTY)

    async def run(self, subject, ctx):
        a = ctx.entity(Kind.ACCOUNT, "github.com:devtmack")
        ctx.claim(subject, Predicate.HAS_ACCOUNT, a)
        return ctx.result()


class AccountToDomain(Source):
    calls = 0
    meta = meta("account_to_domain", Kind.ACCOUNT, Kind.DOMAIN)

    async def run(self, subject, ctx):
        AccountToDomain.calls += 1
        d = ctx.entity(Kind.DOMAIN, "mackdesk.com")
        ctx.claim(subject, Predicate.OWNS_DOMAIN, d)
        return ctx.result()


class EchoBack(Source):
    """Deliberately creates a cycle: username -> the email that found it."""

    meta = meta("echo_back", Kind.USERNAME, Kind.EMAIL)

    async def run(self, subject, ctx):
        e = ctx.entity(Kind.EMAIL, "a@b.co")
        ctx.claim(subject, Predicate.SAME_AS, e)
        return ctx.result()


def runner(store, sources, **cfg):
    return Runner(store, sources, http=client(), config=RunConfig(**cfg))


async def test_seed_expands_outward():
    store = SqliteStore(":memory:")
    seed = Entity(kind=Kind.EMAIL, value="a@b.co")
    report = await runner(store, [EmailToUsername(), UsernameToAccount()]).run(seed)

    assert report.status == "complete"
    kinds = {e.kind for e in store.all_entities()}
    assert kinds == {Kind.EMAIL, Kind.USERNAME, Kind.ACCOUNT}
    assert len(store.all_claims()) == 2
    store.close()


async def test_depth_limit_stops_far_expansion():
    AccountToDomain.calls = 0
    store = SqliteStore(":memory:")
    seed = Entity(kind=Kind.EMAIL, value="a@b.co")
    report = await runner(
        store, [EmailToUsername(), UsernameToAccount(), AccountToDomain()], max_depth=1
    ).run(seed)

    assert report.status == "complete"
    assert AccountToDomain.calls == 0, "account is at depth 2 and must not be expanded"
    # the account was still discovered, just not expanded
    assert any(e.kind is Kind.ACCOUNT for e in store.all_entities())
    store.close()


async def test_request_budget_ends_the_run_cleanly():
    class Fetching(Source):
        meta = meta("fetching", Kind.EMAIL, Kind.USERNAME)

        async def run(self, subject, ctx):
            await ctx.fetch_json("https://example.com/1")
            await ctx.fetch_json("https://example.com/2")
            ctx.claim(subject, Predicate.HAS_ACCOUNT, ctx.entity(Kind.USERNAME, "devtmack"))
            return ctx.result()

    store = SqliteStore(":memory:")
    report = await runner(store, [Fetching()], max_requests=1).run(Entity(kind=Kind.EMAIL, value="a@b.co"))
    assert report.status == "budget"
    assert report.requests == 1
    store.close()


async def test_weak_inference_is_not_expanded_until_a_human_confirms_it():
    store = SqliteStore(":memory:")

    class Weak(Source):
        meta = meta("weak", Kind.USERNAME, Kind.ACCOUNT, Basis.INFERRED)

        async def run(self, subject, ctx):
            a = ctx.entity(Kind.ACCOUNT, "github.com:devtmack")
            claim = ctx.claim(subject, Predicate.HAS_ACCOUNT, a)
            store._weak_claim = claim
            return ctx.result()

    weak = Weak()
    seed = Entity(kind=Kind.USERNAME, value="devtmack")
    report = await runner(store, [weak, AccountToDomain()], max_depth=3).run(seed)

    # 0.4 inference is below the 0.55 gate, so the account is discovered but not expanded
    assert AccountToDomain.calls == 0
    account = next(e for e in store.all_entities() if e.kind is Kind.ACCOUNT)

    store.set_status(store._weak_claim.id, Status.YES)
    report = await runner(store, [weak, AccountToDomain()], max_depth=3).run(seed)
    assert AccountToDomain.calls == 1, "a human yes makes the entity an anchor"
    store.close()


async def test_cycles_terminate():
    store = SqliteStore(":memory:")
    seed = Entity(kind=Kind.EMAIL, value="a@b.co")
    report = await runner(store, [EmailToUsername(), EchoBack()], max_depth=10).run(seed)
    assert report.status == "complete"
    store.close()


async def test_rerun_is_idempotent():
    store = SqliteStore(":memory:")
    seed = Entity(kind=Kind.EMAIL, value="a@b.co")
    sources = [EmailToUsername(), UsernameToAccount()]
    await runner(store, sources).run(seed)
    entities, claims = len(store.all_entities()), len(store.all_claims())
    await runner(store, sources).run(seed)
    assert (len(store.all_entities()), len(store.all_claims())) == (entities, claims)
    store.close()


async def test_a_failing_source_does_not_kill_the_run():
    class Broken(Source):
        meta = meta("broken", Kind.EMAIL, Kind.USERNAME)

        async def run(self, subject, ctx):
            raise RuntimeError("upstream exploded")

    store = SqliteStore(":memory:")
    report = await runner(store, [Broken(), EmailToUsername()]).run(Entity(kind=Kind.EMAIL, value="a@b.co"))
    assert report.status == "complete"
    assert any("broken" in e for e in report.errors)
    assert any(e.kind is Kind.USERNAME for e in store.all_entities())
    store.close()


async def test_blocked_source_is_reported_as_couldnt_check():
    class Blocked(Source):
        meta = meta("blocked_site", Kind.EMAIL, Kind.USERNAME)

        async def run(self, subject, ctx):
            return ctx.result(complete=False, stats={"status": 429})

    store = SqliteStore(":memory:")
    report = await runner(store, [Blocked()]).run(Entity(kind=Kind.EMAIL, value="a@b.co"))
    assert any("blocked_site" in gap and "429" in gap for gap in report.incomplete)
    assert report.claims == 0
    store.close()


async def test_a_cached_source_is_not_called_twice():
    class Counting(Source):
        calls = 0
        meta = SourceMeta(
            name="counting", label="counting", accepts=frozenset({Kind.EMAIL}),
            produces=frozenset({Kind.USERNAME}), cache_ttl=600,
        )

        async def run(self, subject, ctx):
            Counting.calls += 1
            u = ctx.entity(Kind.USERNAME, "devtmack")
            ctx.claim(subject, Predicate.HAS_ACCOUNT, u)
            return ctx.result()

    store = SqliteStore(":memory:")
    seed = Entity(kind=Kind.EMAIL, value="a@b.co")
    first = await runner(store, [Counting()]).run(seed)
    second = await runner(store, [Counting()]).run(seed)

    assert Counting.calls == 1, "second run must come from the cache"
    assert len(store.all_claims()) == 1
    assert second.entities >= 2 and first.claims == 1
    store.close()


async def test_a_source_with_no_ttl_is_always_called():
    class Live(Source):
        calls = 0
        meta = SourceMeta(
            name="live", label="live", accepts=frozenset({Kind.EMAIL}),
            produces=frozenset({Kind.USERNAME}), cache_ttl=0,
        )

        async def run(self, subject, ctx):
            Live.calls += 1
            return ctx.result()

    store = SqliteStore(":memory:")
    seed = Entity(kind=Kind.EMAIL, value="a@b.co")
    await runner(store, [Live()]).run(seed)
    await runner(store, [Live()]).run(seed)
    assert Live.calls == 2
    store.close()


async def test_fresh_run_bypasses_the_cache():
    class Counting2(Source):
        calls = 0
        meta = SourceMeta(
            name="counting2", label="counting2", accepts=frozenset({Kind.EMAIL}),
            produces=frozenset({Kind.USERNAME}), cache_ttl=600,
        )

        async def run(self, subject, ctx):
            Counting2.calls += 1
            return ctx.result()

    store = SqliteStore(":memory:")
    seed = Entity(kind=Kind.EMAIL, value="a@b.co")
    await runner(store, [Counting2()]).run(seed)
    await runner(store, [Counting2()], use_cache=False).run(seed)
    assert Counting2.calls == 2
    store.close()


async def test_a_name_seed_yields_suggestions_and_no_claims():
    from edith_engine.sources.leads import NameLeadsSource

    store = SqliteStore(":memory:")
    report = await runner(store, [NameLeadsSource()]).run(Entity(kind=Kind.NAME, value="John Doe"))

    assert report.status == "complete"
    assert report.claims == 0, "a guessed handle is not evidence"
    handles = [s["value"] for s in report.suggestions]
    assert "johndoe" in handles
    assert all(s["kind"] == "username" for s in report.suggestions)
    store.close()


async def test_rate_limiters_are_shared_across_entities_within_a_run():
    class Two(Source):
        meta = SourceMeta(
            name="two", label="two", accepts=frozenset({Kind.EMAIL, Kind.USERNAME}),
            produces=frozenset({Kind.USERNAME}), cache_ttl=0,
        )

        async def run(self, subject, ctx):
            u = ctx.entity(Kind.USERNAME, "x" + subject.id[-6:])
            ctx.claim(subject, Predicate.HAS_ACCOUNT, u)
            return ctx.result()

    store = SqliteStore(":memory:")
    r = runner(store, [Two()])
    await r.run(Entity(kind=Kind.EMAIL, value="a@b.co"))
    limiter = r._limiters["two"]
    assert r._limiter_for(Two()) is limiter, "pacing must persist across entities"
    store.close()


async def test_independent_sources_run_concurrently():
    import asyncio
    import time

    class Slow(Source):
        def __init__(self, name):
            self.meta = SourceMeta(
                name=name, label=name, accepts=frozenset({Kind.EMAIL}),
                produces=frozenset({Kind.USERNAME}), cache_ttl=0,
            )

        async def run(self, subject, ctx):
            await asyncio.sleep(0.2)
            return ctx.result()

    store = SqliteStore(":memory:")
    r = runner(store, [Slow("a"), Slow("b"), Slow("c")])
    started = time.monotonic()
    await r.run(Entity(kind=Kind.EMAIL, value="a@b.co"))
    elapsed = time.monotonic() - started
    assert elapsed < 0.45, f"three 0.2s sources took {elapsed:.2f}s; they did not overlap"
    store.close()


async def test_a_name_found_on_a_profile_is_not_expanded():
    calls = {"name_search": 0}

    class NameFromEmail(Source):
        meta = SourceMeta(name="name_from_email", label="x", accepts=frozenset({Kind.EMAIL}),
                          produces=frozenset({Kind.NAME}), cache_ttl=0)

        async def run(self, subject, ctx):
            name = ctx.entity(Kind.NAME, "John Doe")
            ctx.claim(subject, Predicate.HAS_NAME, name)
            return ctx.result()

    class NameSearch(Source):
        meta = SourceMeta(name="name_search", label="x", accepts=frozenset({Kind.NAME}),
                          produces=frozenset({Kind.ACCOUNT}), cache_ttl=0)

        async def run(self, subject, ctx):
            calls["name_search"] += 1
            return ctx.result()

    store = SqliteStore(":memory:")
    await runner(store, [NameFromEmail(), NameSearch()], max_depth=3).run(
        Entity(kind=Kind.EMAIL, value="a@b.co")
    )
    assert calls["name_search"] == 0, "a name seen on a profile must not trigger a name search"
    store.close()


async def test_a_name_seed_still_expands():
    calls = {"n": 0}

    class NameSearch2(Source):
        meta = SourceMeta(name="name_search2", label="x", accepts=frozenset({Kind.NAME}),
                          produces=frozenset({Kind.ACCOUNT}), cache_ttl=0)

        async def run(self, subject, ctx):
            calls["n"] += 1
            return ctx.result()

    store = SqliteStore(":memory:")
    await runner(store, [NameSearch2()]).run(Entity(kind=Kind.NAME, value="John Doe"))
    assert calls["n"] == 1
    store.close()


async def test_a_handle_link_alone_does_not_expand():
    calls = {"n": 0}

    class UserToAccount(Source):
        meta = SourceMeta(name="user_to_account", label="x", accepts=frozenset({Kind.USERNAME}),
                          produces=frozenset({Kind.ACCOUNT}), cache_ttl=0)

        async def run(self, subject, ctx):
            account = ctx.entity(Kind.ACCOUNT, "github.com:foo")
            ctx.claim(subject, Predicate.HAS_ACCOUNT, account, match=Match.HANDLE)
            return ctx.result()

    class AccountSource(Source):
        meta = SourceMeta(name="account_source", label="x", accepts=frozenset({Kind.ACCOUNT}),
                          produces=frozenset({Kind.NAME}), cache_ttl=0)

        async def run(self, subject, ctx):
            calls["n"] += 1
            return ctx.result()

    store = SqliteStore(":memory:")
    await runner(store, [UserToAccount(), AccountSource()], max_depth=3).run(
        Entity(kind=Kind.USERNAME, value="foo")
    )
    assert calls["n"] == 0, "a shared handle must not expand on its own"
    store.close()
