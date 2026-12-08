"""Name -> GitHub. Every person and account here is made up."""

import httpx

from edith_engine.model import Basis, Entity, Kind, Match, Predicate, assess
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.profiles import build_profile
from edith_engine.sources.base import RateLimiter, SourceContext
from edith_engine.sources.github_name import MAX_CANDIDATES, GitHubNameSource
from edith_engine.store.sqlite import SqliteStore


def user(login, name, **extra):
    return {"login": login, "name": name, "html_url": f"https://github.com/{login}", **extra}


def client(search: dict | int, profiles: dict[str, dict | int], seen: list | None = None) -> SafeClient:
    async def resolver(host, port):
        return ["93.184.216.34"]

    def handler(request):
        if seen is not None:
            seen.append(request.url)
        path = request.url.path
        if path == "/search/users":
            if isinstance(search, int):
                return httpx.Response(search, json={"message": "nope"})
            return httpx.Response(200, json=search)  # fresh per call
        if path.startswith("/users/"):
            body = profiles.get(path.rsplit("/", 1)[1])
            if body is None:
                return httpx.Response(404)
            if isinstance(body, int):
                return httpx.Response(body)
            return httpx.Response(200, json=body)
        return httpx.Response(404)

    return SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(handler), resolver=resolver))


def hits(*logins, total=None):
    return {"total_count": len(logins) if total is None else total,
            "items": [{"login": login} for login in logins]}


async def run(name, http):
    source = GitHubNameSource()
    subject = Entity(kind=Kind.NAME, value=name)
    ctx = SourceContext(source=source.meta, http=http, secrets={}, limiter=RateLimiter(per_minute=60000))
    return subject, await source.run(subject, ctx)


def account_claims(result, subject):
    return [c for c in result.claims if c.predicate is Predicate.HAS_ACCOUNT and c.subject_id == subject.id]


async def test_exact_name_is_kept_and_near_misses_are_dropped():
    http = client(hits("aquill", "averyq", "quillavery"), {
        "aquill": user("aquill", "Avery Quill", location="Lowell, ZZ", company="Example Co"),
        "averyq": user("averyq", "Avery Quillson"),
        "quillavery": user("quillavery", None),
    })
    subject, result = await run("Avery Quill", http)

    links = account_claims(result, subject)
    assert len(links) == 1
    account = next(e for e in result.entities if e.id == links[0].object_id)
    assert account.value == "github.com:aquill"
    assert links[0].basis is Basis.THIRD_PARTY
    assert links[0].match is Match.NAME
    assert {e.value for e in result.entities if e.kind is Kind.ACCOUNT} == {"github.com:aquill"}
    assert result.stats["matched"] == 1 and result.stats["checked"] == 3
    assert result.complete is True


async def test_one_match_alone_never_scores_above_possible():
    http = client(hits("aquill"), {"aquill": user("aquill", "Avery Quill")})
    subject, result = await run("Avery Quill", http)

    label = assess(account_claims(result, subject)).label
    assert label in {"weak", "possible"}
    assert label == "weak", "third-party name match should sit below possible on its own"


async def test_matching_ignores_case_spacing_and_width():
    http = client(hits("aquill"), {"aquill": user("aquill", "  AVERY   quill ")})
    subject, result = await run("avery Quill", http)
    assert len(account_claims(result, subject)) == 1


async def test_a_common_name_gives_separate_weak_leads_not_one_identity():
    logins = ["jrowan1", "jrowan2", "jrowan3", "jrowan4"]
    http = client(hits(*logins, total=4), {
        login: user(login, "Jordan Rowan", location=f"Town {i}, ZZ") for i, login in enumerate(logins)
    })
    subject, result = await run("Jordan Rowan", http)

    links = account_claims(result, subject)
    assert len(links) == 4
    assert all(assess([c]).label == "weak" for c in links)
    assert result.stats["ambiguous"] is True
    assert not [c for c in result.claims if c.predicate is Predicate.SAME_AS]
    accounts = {c.object_id for c in links}
    assert not [c for c in result.claims if c.subject_id in accounts and c.object_id in accounts]

    # Stored and resolved, the name does not pull any stranger's facts into a profile.
    store = SqliteStore(":memory:")
    try:
        for e in result.entities + [subject]:
            store.put_entity(e)
        for c in result.claims:
            store.put_claim(c)
        profile = build_profile(store, subject.id)
        assert profile.component == [subject.id]
        assert profile.locations == []
    finally:
        store.close()


async def test_username_guesses_are_suggestions_not_claims():
    http = client(hits("aquill", "averyq"), {
        "aquill": user("aquill", "Avery Quill"), "averyq": user("averyq", "Avery Q"),
    })
    subject, result = await run("Avery Quill", http)

    suggestions = result.stats["suggestions"]
    assert suggestions == [{"kind": "username", "value": "aquill",
                            "reason": "GitHub account with this exact name"}]
    assert not [e for e in result.entities if e.kind is Kind.USERNAME]


async def test_a_quote_in_the_name_cannot_break_out_of_the_query():
    seen: list = []
    subject, result = await run('Riley "Quill"', client(hits(), {}, seen))
    search = next(u for u in seen if u.path == "/search/users")
    assert search.params["q"] == 'fullname:"Riley Quill" type:user'


async def test_result_cap():
    logins = [f"rquill{i}" for i in range(MAX_CANDIDATES + 5)]
    seen: list = []
    http = client(hits(*logins, total=40), {login: user(login, "Riley Quill") for login in logins}, seen)
    subject, result = await run("Riley Quill", http)

    search = next(u for u in seen if u.path == "/search/users")
    assert search.params["per_page"] == str(MAX_CANDIDATES)
    assert len([u for u in seen if u.path.startswith("/users/")]) == MAX_CANDIDATES
    assert len(account_claims(result, subject)) == MAX_CANDIDATES
    assert result.stats["total"] == 40
    assert result.complete is True, "matches were found, so the gap cannot read as a negative"


async def test_search_rate_limit_is_reported_not_silently_empty():
    subject, result = await run("Avery Quill", client(403, {}))
    assert result.complete is False
    assert result.stats["status"] == 403
    assert result.claims == []


async def test_no_match_after_checking_everything_is_a_clean_negative():
    http = client(hits("averyq"), {"averyq": user("averyq", "Avery Quillson")})
    subject, result = await run("Avery Quill", http)
    assert result.claims == []
    assert result.complete is True
    assert result.stats["suggestions"] == []


async def test_unchecked_hits_without_a_match_are_incomplete():
    # One profile could not be read and more hits sit past the cap: "no match" would be a lie.
    http = client(hits("averyq", "blocked", total=25), {
        "averyq": user("averyq", "Avery Quillson"), "blocked": 403,
    })
    subject, result = await run("Avery Quill", http)
    assert result.claims == []
    assert result.complete is False
    assert result.stats["checked"] == 1


async def test_validation_error_from_github_is_empty_not_a_crash():
    subject, result = await run("Avery Quill", client(422, {}))
    assert result.claims == [] and result.complete is True
