import httpx
import pytest

from edith.config import Settings
from edith.correlate import build_profile, effective_confidence
from edith.db import Database
from edith.modules import Finding, email_xposedornot
from edith.modules.breach_catalog import CATALOG_URL, BreachCatalog, load_catalog
from edith.modules.email_xposedornot import XposedOrNotModule

CATALOG = [
    {"Name": "Adobe", "Title": "Adobe", "Domain": "adobe.com", "BreachDate": "2013-10-04", "PwnCount": 152445165,
     "DataClasses": ["Email addresses", "Password hints", "Passwords"], "IsVerified": True,
     "IsFabricated": False, "IsSpamList": False, "Description": "<b>Big</b> breach"},
    {"Name": "Collection1", "Title": "Collection #1", "Domain": "", "BreachDate": "2019-01-07",
     "PwnCount": 772904991, "DataClasses": ["Email addresses", "Passwords"], "IsVerified": False,
     "IsFabricated": False, "IsSpamList": True, "Description": ""},
]

XON = {"ExposedBreaches": {"breaches_details": [
    {"breach": "Adobe", "domain": "adobe.com", "xposed_data": "Email addresses;Usernames",
     "xposed_date": "2013", "xposed_records": 152445165, "password_risk": "easytocrack", "verified": "Yes"},
    {"breach": "SmallForum", "domain": "smallforum.example", "xposed_data": "Email addresses;IP addresses",
     "xposed_date": "2021", "xposed_records": 1200, "password_risk": "plaintext", "verified": "Yes"},
]}}


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(email_xposedornot, "_pace", lambda: None)
    monkeypatch.setattr(email_xposedornot.time, "sleep", lambda s: None)


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def _settings():
    return Settings(password_hash="x", secret_key="x" * 40)


def test_catalog_matches_name_title_and_domain():
    cat = BreachCatalog(CATALOG)
    assert cat.match("adobe")["Name"] == "Adobe"
    assert cat.match("Collection #1")["Name"] == "Collection1"
    assert cat.match("Adobe Systems", "www.adobe.com")["Name"] == "Adobe"
    assert cat.match("Nope", "nowhere.example") is None


def test_catalog_cached_and_failure_is_none():
    db = Database(":memory:")
    calls = []

    def handler(req):
        calls.append(req.url)
        return httpx.Response(200, json=CATALOG)

    assert load_catalog(db, client=_client(handler)) is not None
    assert load_catalog(db, client=_client(handler)) is not None
    assert len(calls) == 1
    assert load_catalog(None, client=_client(lambda r: httpx.Response(503))) is None


def test_xposedornot_enriched_from_catalog_and_cached():
    db = Database(":memory:")
    calls = []

    def handler(req):
        calls.append(str(req.url))
        if str(req.url).startswith(CATALOG_URL):
            return httpx.Response(200, json=CATALOG)
        assert req.url.params["email"] == "a@b.com"
        return httpx.Response(200, json=XON)

    mod = XposedOrNotModule()
    res = mod.run("a@b.com", _settings(), cache=db, client=_client(handler))
    by = {f.site: f for f in res.findings}
    adobe = by["Adobe"]
    assert adobe.confidence == "high"  # verified in the catalog
    assert adobe.data["data_classes"] == ["Email addresses", "Password hints", "Passwords", "Usernames"]
    assert "passwords weakly hashed" in adobe.data["flags"]
    assert adobe.data["source"] == "xposedornot"
    small = by["SmallForum"]
    assert small.confidence == "medium"
    assert "not in HIBP catalog" in small.data["flags"]
    assert small.data["data_classes"] == ["Email addresses", "IP addresses"]
    assert res.findings[0].site == "SmallForum"  # newest first
    assert "1 not in HIBP's catalog" in res.message
    n = len(calls)
    mod.run("A@b.com", _settings(), cache=db, client=_client(handler))
    assert len(calls) == n  # both lookup and catalog came from cache


def test_xposedornot_not_found_and_rate_limit():
    mod = XposedOrNotModule()
    res = mod.run("x@y.com", _settings(), client=_client(lambda r: httpx.Response(404)))
    assert res.findings == [] and res.message == "Not in any known breach"
    res = mod.run("x@y.com", _settings(), client=_client(lambda r: httpx.Response(200, json={"ExposedBreaches": None})))
    assert res.findings == []

    hits = []

    def limited(req):
        hits.append(1)
        return httpx.Response(429, headers={"Retry-After": "2"})

    with pytest.raises(RuntimeError, match="free limit"):
        mod.run("x@y.com", _settings(), client=_client(limited))
    assert len(hits) == 1  # a 429 is the 25/hour cap: waiting seconds can't clear it


def test_xposedornot_retries_a_server_error_and_handles_a_date_retry_after():
    mod = XposedOrNotModule()
    calls = []

    def flaky(req):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(503)
        return httpx.Response(200, json={"ExposedBreaches": None})

    assert mod.run("x@y.com", _settings(), client=_client(flaky)).findings == []
    assert len(calls) == 3  # two 503s, then the answer

    calls.clear()

    def capped(req):
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "Wed, 09 Dec 2026 00:00:00 GMT"})

    with pytest.raises(RuntimeError, match="free limit"):
        mod.run("x@y.com", _settings(), client=_client(capped))  # an HTTP-date must not crash
    assert len(calls) == 1


def test_xposedornot_limit_is_remembered_between_lookups():
    db = Database(":memory:")
    mod = XposedOrNotModule()
    with pytest.raises(RuntimeError, match="free limit"):
        mod.run("x@y.com", _settings(), cache=db, client=_client(lambda r: httpx.Response(429)))
    assert db.cache_get("xon:x@y.com:limited", 3600) is not None  # remembered, so the next try fails fast

    def never(req):  # a second lookup must not reach the API
        raise AssertionError("called the API while the limit was known")

    with pytest.raises(RuntimeError, match="free limit"):
        mod.run("x@y.com", _settings(), cache=db, client=_client(never))


def test_xposedornot_can_be_turned_off():
    s = _settings()
    assert XposedOrNotModule().enabled(s)[0]
    off = Settings(password_hash="x", secret_key="x" * 40, xposedornot_enabled=False)
    assert not XposedOrNotModule().enabled(off)[0]


def test_breach_confirmed_by_both_sources():
    db = Database(":memory:")
    case = db.create_case("email", "a@b.com")

    def add(module, name, conf):
        job = db.create_job(case, module)
        db.add_findings(case, job, module, [Finding(site=name, url="", confidence=conf, summary="",
                                                    data={"breach": name, "domain": "adobe.com"})])

    add("xposedornot", "Adobe", "medium")
    add("hibp", "adobe", "medium")
    add("xposedornot", "SmallForum", "medium")
    prof = build_profile(db, case)
    assert set(prof.corroborated_breaches) == {"adobe"}
    assert prof.corroborated == {}  # breaches are not accounts
    by = {(f["module"], f["site"]): f for f in db.findings_for(case)}
    assert effective_confidence(by[("xposedornot", "Adobe")], prof) == ("high", True)
    assert effective_confidence(by[("hibp", "adobe")], prof) == ("high", True)
    assert effective_confidence(by[("xposedornot", "SmallForum")], prof) == ("medium", False)
