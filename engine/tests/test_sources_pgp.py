"""PGP keyserver sources, against canned HKP replies. No network.

Every identity here is made up (example.com / example.org addresses, invented
fingerprints).
"""

import httpx

from edith_engine.model import Basis, Entity, Kind, Match, Predicate
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.runner import RunConfig, Runner
from edith_engine.sources.base import RateLimit, RateLimiter, SourceContext, SourceMeta
from edith_engine.sources.pgp import (
    OpenPgpKeysSource,
    ProtonKeysSource,
    UbuntuKeysSource,
    parse_index,
    split_uid,
)
from edith_engine.store.sqlite import SqliteStore

ADDRESS = "jane.doe@example.com"
FPR = "0123456789ABCDEF0123456789ABCDEF01234567"
FPR2 = "FEDCBA9876543210FEDCBA9876543210FEDCBA98"

INDEX = (
    "info:1:1\n"
    f"pub:{FPR}:1:4096:1577836800::\n"
    "uid:Jane%20Doe%20%3Cjane.doe%40example.com%3E:1577836800::\n"
    "uid:Jane%20Doe%20(work)%20%3Cjdoe%40example.org%3E:1577836800::\n"
)

# Ubuntu's search matches substrings: the second key is for someone else.
UBUNTU_INDEX = (
    "info:1:2\n"
    f"pub:{FPR}:1:4096:1577836800::\n"
    "uid:Jane%20Doe%20%3Cjane.doe%40example.com%3E:1577836800::\n"
    f"pub:{FPR2}:22:256:1609459200::r\n"
    "uid:Other%20Person%20%3Cnotjane.doe%40example.com%3E:1609459200::\n"
)

PROTON_NONE = "info:1:0\n"


def client(routes: dict[str, object], calls: list[str] | None = None) -> SafeClient:
    """routes: host -> a callable returning a *fresh* Response, or an exception to raise."""

    async def resolver(host, port):
        return ["93.184.216.34"]

    def handler(request):
        if calls is not None:
            calls.append(str(request.url))
        # The pinned transport dials the resolved IP; the name stays in Host.
        route = routes.get(request.headers.get("host", "").split(":")[0])
        if route is None:
            return httpx.Response(404)
        if isinstance(route, Exception):
            raise route
        return route()

    return SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(handler), resolver=resolver))


def text(status: int, body: str = ""):
    return lambda: httpx.Response(status, text=body)


def ctx_for(source, http):
    return SourceContext(source=source.meta, http=http, secrets={},
                         limiter=RateLimiter(per_minute=60000), sleep=_no_sleep)


async def _no_sleep(_seconds):
    return None


async def run(source, http):
    subject = Entity(kind=Kind.EMAIL, value=ADDRESS)
    return subject, await source.run(subject, ctx_for(source, http))


# --- parsing -----------------------------------------------------------------

def test_index_parsing():
    keys = parse_index(INDEX)
    assert len(keys) == 1
    assert keys[0]["fingerprint"] == FPR
    assert keys[0]["created"] == "2020-01-01"
    assert keys[0]["uids"][1] == "Jane Doe (work) <jdoe@example.org>"
    assert parse_index(UBUNTU_INDEX)[1]["revoked"] is True


def test_no_keys_and_garbage_are_told_apart():
    assert parse_index(PROTON_NONE) == []
    assert parse_index("") == []
    assert parse_index("<html><body>Service unavailable</body></html>") is None


def test_uid_splitting():
    assert split_uid("Jane Doe (work) <jane@example.com>") == ("Jane Doe", "jane@example.com")
    assert split_uid("jane@example.com <Jane Doe>") == ("Jane Doe", "jane@example.com")
    assert split_uid("jane@example.com") == ("", "jane@example.com")
    assert split_uid("Jane Doe") == ("Jane Doe", "")


# --- claims ------------------------------------------------------------------

async def test_verified_keyserver_emits_key_names_and_other_emails():
    http = client({"keys.openpgp.org": text(200, INDEX)})
    subject, result = await run(OpenPgpKeysSource(), http)

    published = [c for c in result.claims if c.predicate is Predicate.PUBLISHED_KEY]
    assert len(published) == 1
    assert published[0].subject_id == subject.id
    assert published[0].basis is Basis.PLATFORM
    assert published[0].match is Match.EXACT

    key = next(e for e in result.entities if e.kind is Kind.PGP_KEY)
    assert key.value == FPR
    assert key.attrs["created"] == "2020-01-01"
    assert key.attrs["server"] == "pgp_openpgp"

    on_key = [c for c in result.claims if c.subject_id == key.id]
    names = [c for c in on_key if c.predicate is Predicate.HAS_NAME]
    assert len(names) == 1, "the same name on two UIDs is one claim"
    assert names[0].basis is Basis.SELF, "the key owner typed the name"

    emails = [c for c in on_key if c.predicate is Predicate.HAS_EMAIL]
    assert len(emails) == 1, "only the *additional* address, not the one we searched"
    other = next(e for e in result.entities if e.id == emails[0].object_id)
    assert other.value == "jdoe@example.org"
    assert emails[0].basis is Basis.PLATFORM
    assert result.stats == {"found": True, "keys": 1}
    assert result.complete is True


async def test_trust_tier_differs_per_server():
    http = client({
        "keys.openpgp.org": text(200, INDEX),
        "api.protonmail.ch": text(200, INDEX),
        "keyserver.ubuntu.com": text(200, INDEX),
    })
    tiers = {}
    for source in (OpenPgpKeysSource(), ProtonKeysSource(), UbuntuKeysSource()):
        _, result = await run(source, http)
        published = next(c for c in result.claims if c.predicate is Predicate.PUBLISHED_KEY)
        email = next(c for c in result.claims if c.predicate is Predicate.HAS_EMAIL)
        name = next(c for c in result.claims if c.predicate is Predicate.HAS_NAME)
        tiers[source.meta.name] = (published.basis, email.basis, name.basis)

    assert tiers["pgp_openpgp"] == (Basis.PLATFORM, Basis.PLATFORM, Basis.SELF)
    assert tiers["pgp_proton"] == (Basis.PLATFORM, Basis.PLATFORM, Basis.SELF)
    assert tiers["pgp_ubuntu"] == (Basis.THIRD_PARTY, Basis.THIRD_PARTY, Basis.THIRD_PARTY)


async def test_ubuntu_substring_hits_for_other_addresses_are_dropped():
    http = client({"keyserver.ubuntu.com": text(200, UBUNTU_INDEX)})
    _, result = await run(UbuntuKeysSource(), http)
    keys = [e for e in result.entities if e.kind is Kind.PGP_KEY]
    assert [k.value for k in keys] == [FPR]
    assert all("notjane" not in e.value for e in result.entities)


async def test_short_key_id_is_skipped_not_crashed():
    http = client({"keyserver.ubuntu.com": text(200, "info:1:1\npub:ABCD:1:2048:1577836800::\n"
                                                      "uid:%3Cjane.doe%40example.com%3E:::\n")})
    _, result = await run(UbuntuKeysSource(), http)
    assert result.claims == []
    assert result.complete is True


# --- no result vs couldn't check -----------------------------------------------

async def test_404_is_no_keys():
    for source, host in ((OpenPgpKeysSource(), "keys.openpgp.org"),
                         (UbuntuKeysSource(), "keyserver.ubuntu.com")):
        _, result = await run(source, client({host: text(404, "No keys found")}))
        assert result.claims == []
        assert result.complete is True
        assert result.stats["found"] is False


async def test_proton_info_1_0_is_no_keys():
    _, result = await run(ProtonKeysSource(), client({"api.protonmail.ch": text(200, PROTON_NONE)}))
    assert result.claims == []
    assert result.complete is True
    assert result.stats == {"found": False, "keys": 0}


async def test_rate_limit_is_couldnt_check():
    _, result = await run(OpenPgpKeysSource(), client({"keys.openpgp.org": text(429)}))
    assert result.complete is False
    assert result.stats["status"] == 429
    assert result.claims == []


async def test_unreadable_200_is_couldnt_check():
    _, result = await run(UbuntuKeysSource(),
                          client({"keyserver.ubuntu.com": text(200, "<html>maintenance</html>")}))
    assert result.complete is False
    assert result.stats["reason"] == "unexpected payload"


async def test_connection_failure_is_couldnt_check():
    _, result = await run(ProtonKeysSource(),
                          client({"api.protonmail.ch": httpx.ConnectError("refused")}))
    assert result.complete is False
    assert result.claims == []


async def test_request_is_the_machine_readable_index():
    calls: list[str] = []
    await run(OpenPgpKeysSource(), client({"keys.openpgp.org": text(404)}, calls))
    url = httpx.URL(calls[0])
    assert url.scheme == "https"
    assert url.path == "/pks/lookup"
    assert dict(url.params) == {"op": "index", "options": "mr", "search": ADDRESS}


# --- one server failing does not fail the run ----------------------------------

def _fast(source):
    """Same source, test-speed rate limit (the runner builds its own limiter)."""
    m = source.meta
    source.meta = SourceMeta(name=m.name, label=m.label, accepts=m.accepts, produces=m.produces,
                             basis=m.basis, cost=m.cost, rate=RateLimit(per_minute=60000),
                             retries=0, citation=m.citation)
    return source


async def test_one_server_down_does_not_fail_the_run(tmp_path):
    http = client({
        "keys.openpgp.org": text(200, INDEX),
        "api.protonmail.ch": httpx.ConnectError("refused"),
        "keyserver.ubuntu.com": text(503),
    })
    store = SqliteStore(str(tmp_path / "edith.db"))
    sources = [_fast(OpenPgpKeysSource()), _fast(ProtonKeysSource()), _fast(UbuntuKeysSource())]
    runner = Runner(store, sources, http=http, config=RunConfig(max_depth=0, use_cache=False))
    report = await runner.run(Entity(kind=Kind.EMAIL, value=ADDRESS))

    assert report.status == "complete"
    assert report.errors == []
    assert sorted(report.incomplete) == ["pgp_proton: ConnectError", "pgp_ubuntu: 503"]
    published = [c for c in store.all_claims() if c.predicate is Predicate.PUBLISHED_KEY]
    assert [c.source.id for c in published] == ["pgp_openpgp"]


async def test_names_and_other_emails_reach_the_profile(tmp_path):
    from edith_engine.profiles import build_profile

    store = SqliteStore(str(tmp_path / "edith.db"))
    runner = Runner(store, [_fast(OpenPgpKeysSource())], http=client({"keys.openpgp.org": text(200, INDEX)}),
                    config=RunConfig(max_depth=0, use_cache=False))
    report = await runner.run(Entity(kind=Kind.EMAIL, value=ADDRESS))
    profile = build_profile(store, report.seed_id)
    assert [i.value for i in profile.names] == ["Jane Doe"]
    assert "jdoe@example.org" in [i.value for i in profile.emails]
