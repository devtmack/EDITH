"""Profile details: date reading, field mapping, the new email modules, pictures and the timeline."""

import io
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from edith import avatars as av
from edith.config import Settings
from edith.correlate import build_profile
from edith.db import Database
from edith.enrich import as_list, parse_date, picture_url, profile_details
from edith.modules import Finding, Module, ModuleResult, all_modules, email_duolingo, email_github, email_pgp
from edith.web import create_app

from .conftest import login
from .test_modules import _maigret_result
from edith.modules import username_maigret


# ---- dates and fields --------------------------------------------------------------

@pytest.mark.parametrize("raw,want", [
    ("2019-04-02T10:11:12Z", "2019-04-02"),
    ("2019-04-02 10:11:12", "2019-04-02"),
    ("2019/4/2", "2019-04-02"),
    (1554199872, "2019-04-02"),
    ("1554199872000", "2019-04-02"),
    ("02.04.2019", "2019-04-02"),
    ("25/04/2019", "2019-04-25"),
    ("04/25/2019", "2019-04-25"),
    ("04/02/2019", "2019"),  # day and month could be either way round
    ("Tue, 02 Apr 2019 10:11:12 GMT", "2019-04-02"),
    ("April 2, 2019", "2019-04-02"),
    ("2 April 2019", "2019-04-02"),
    ("Joined April 2019", "2019-04"),
    ("2019-04", "2019-04"),
    ("joined 2019", "2019"),
    ("since 2019", "2019"),
])
def test_parse_date(raw, want):
    assert parse_date(raw) == want


@pytest.mark.parametrize("raw", [None, "", True, "soon", "0000-00-00", "1970-01-01", "2999-01-01", 0, "13/13/2019"])
def test_parse_date_rejects_junk(raw):
    assert parse_date(raw) is None


def test_lists_and_pictures():
    assert as_list("['a', 'b']") == ["a", "b"]
    assert as_list(["a", " ", "b"]) == ["a", "b"]
    assert as_list("plain") == ["plain"]
    assert as_list("[not python") == ["[not python"]
    assert picture_url("//cdn.example/a.png") == "https://cdn.example/a.png"
    assert picture_url("/a.png", "https://site.example/u/jane") == "https://site.example/a.png"
    for bad in ("javascript:alert(1)", "data:image/png;base64,AAAA", "/a.png", "ftp://x.example/a", 3, "https://nodot/a"):
        assert picture_url(bad) is None, bad


def test_profile_details_maps_site_fields():
    d = profile_details({
        "image": "https://cdn.example/jane.jpg", "avatar": "https://cdn.example/jane.jpg",
        "created_at": "2015-06-01T00:00:00Z", "latest_activity_at": "1700000000",
        "bio": "  Hiker. ", "follower_count": "1.2k", "following_count": "56", "karma": 7,
        "company": "Acme", "email": "['jane@example.com', 'nope']", "phone": "+1 757 555 0100",
    })
    assert d["avatars"] == ["https://cdn.example/jane.jpg"]
    assert {"date": "2015-06-01", "what": "Account created"} in d["events"]
    assert {"date": "2023-11-14", "what": "Last active"} in d["events"]
    assert d["bio"] == "Hiker."
    assert d["stats"] == {"followers": 1200, "following": 56, "karma": 7}
    assert d["work"] == ["Acme"]
    assert d["emails"] == ["jane@example.com"]
    assert d["phones"] == ["+1 757 555 0100"]
    assert profile_details({"uid": "1", "image": "not a url"}) == {}


def test_maigret_keeps_profile_details():
    res = username_maigret.findings_from_results({
        "Parsed": _maigret_result("Claimed", ids={
            "fullname": "Jane Doe", "image": "https://cdn.example/j.png", "created_at": "2016-01-05",
            "bio": "hello", "follower_count": "12"}),
        "Plain": _maigret_result("Claimed"),
    })
    by = {f.site: f for f in res.findings}
    d = by["Parsed"].data
    assert d["avatars"] == ["https://cdn.example/j.png"]
    assert d["events"] == [{"date": "2016-01-05", "what": "Account created"}]
    assert d["bio"] == "hello" and d["stats"] == {"followers": 12}
    assert "avatars" not in by["Plain"].data
    assert res.stats["with_details"] == 1
    assert "profile details from 1" in res.message


def test_new_email_modules_are_registered():
    names = {m.name for m in all_modules() if "email" in m.kinds}
    assert {"github_email", "duolingo", "pgp"} <= names


# ---- GitHub by email -----------------------------------------------------------------

def _commit(email, name, date, login=None, repo="jane/app"):
    author = {"login": login, "html_url": f"https://github.com/{login}",
              "avatar_url": f"https://avatars.githubusercontent.com/{login}"} if login else None
    return {"author": author, "commit": {"author": {"email": email, "name": name, "date": date}},
            "repository": {"full_name": repo}}


def test_github_email_links_commits_to_accounts():
    items = [
        _commit("jane@example.com", "Jane Doe", "2018-03-01T10:00:00Z", "janedoe"),
        _commit("Jane@Example.com", "jd", "2021-07-09T10:00:00+02:00", "janedoe", "janedoe/dots"),
        _commit("jane@example.com", "Jane D", "2017-01-01T00:00:00Z"),
        _commit("other@example.com", "Someone", "2019-01-01T00:00:00Z", "someone"),
    ]
    out = email_github.findings_from_commits(items, "jane@example.com")
    acct, loose = out
    assert acct.site == "GitHub: janedoe" and acct.confidence == "high"
    assert acct.data["usernames"] == ["janedoe"] and acct.data["names"] == ["Jane Doe", "jd"]
    assert acct.data["avatars"] == ["https://avatars.githubusercontent.com/janedoe"]
    assert [e["date"] for e in acct.data["events"]] == ["2018-03-01", "2021-07-09"]
    assert acct.data["repos"] == ["jane/app", "janedoe/dots"]
    assert loose.confidence == "medium" and loose.data["names"] == ["Jane D"] and "usernames" not in loose.data
    assert all("someone" not in str(f.data) for f in out)


def test_github_email_module_merges_profile_and_commits():
    user = {"login": "janedoe", "name": "Jane Doe", "email": "jane@example.com", "location": "Norfolk",
            "html_url": "https://github.com/janedoe", "created_at": "2012-05-05T00:00:00Z",
            "avatar_url": "https://avatars.githubusercontent.com/janedoe", "followers": 3}

    def handler(req: httpx.Request):
        if req.url.path == "/search/commits":
            return httpx.Response(200, json={"total_count": 1, "items": [
                _commit("jane@example.com", "Jane Doe", "2018-03-01T10:00:00Z", "janedoe")]})
        if req.url.path == "/search/users":
            assert req.url.params["q"] == "jane@example.com in:email"
            return httpx.Response(200, json={"total_count": 1, "items": [{"login": "janedoe"}]})
        if req.url.path == "/users/janedoe":
            return httpx.Response(200, json=user)
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    res = email_github.GithubEmailModule().run("jane@example.com", Settings(), client=client)
    assert len(res.findings) == 1  # the profile is merged into the commit match, not listed twice
    f = res.findings[0]
    assert f.data["locations"] == ["Norfolk"]
    assert {"date": "2012-05-05", "what": "GitHub account created"} in f.data["events"]
    assert f.data["stats"]["followers"] == 3
    assert res.stats == {"accounts": 1, "commits": 1}

    limited = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403)))
    with pytest.raises(RuntimeError, match="rate limit"):
        email_github.GithubEmailModule().run("jane@example.com", Settings(), client=limited)


# ---- Duolingo ------------------------------------------------------------------------

DUO_USER = {
    "username": "janedoe9", "name": "Jane", "picture": "//simg-ssl.duolingo.com/ssr-avatars/123/abc",
    "creationDate": 1554199872, "profileCountry": "US", "streak": 40, "totalXp": 9000, "hasPlus": True,
    "hasGoogleId": True, "hasFacebookId": False, "hasPhoneNumber": True, "emailVerified": True, "id": 123,
    "courses": [{"title": "Spanish", "learningLanguage": "es", "xp": 8000}], "bio": "",
}


def test_duolingo_profile():
    seen = {}

    def handler(req):
        seen["email"] = req.url.params["email"]
        return httpx.Response(200, json={"users": [DUO_USER]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    res = email_duolingo.DuolingoModule().run("jane@example.com", Settings(), client=client)
    f = res.findings[0]
    assert seen["email"] == "jane@example.com"
    assert f.confidence == "high" and f.url == "https://www.duolingo.com/profile/janedoe9"
    assert f.data["avatars"] == ["https://simg-ssl.duolingo.com/ssr-avatars/123/abc/xlarge"]
    assert f.data["events"] == [{"date": "2019-04-02", "what": "Duolingo account created"}]
    assert f.data["usernames"] == ["janedoe9"] and f.data["locations"] == ["US"]
    assert "linked to Google, a phone number" in f.summary
    assert f.data["stats"] == {"streak": 40, "xp": 9000}


def test_duolingo_none_default_picture_and_refusal():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"users": []})))
    assert email_duolingo.DuolingoModule().run("x@example.com", Settings(), client=client).findings == []
    u = {**DUO_USER, "picture": "//simg-ssl.duolingo.com/avatar/default_2"}
    assert email_duolingo.finding_from_user(u).data["avatars"] == []
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    with pytest.raises(RuntimeError, match="refused"):
        email_duolingo.DuolingoModule().run("x@example.com", Settings(), client=client)


# ---- PGP keys --------------------------------------------------------------------------

INDEX = """info:1:2
pub:6AFDDB6B447170715E61ADE5E40F771F68294F39:19:1027:1711673453::
uid:Jane Doe (work) <jane@example.com>:1711673453::
uid:Jane Doe <jane.doe%3Aold@example.org>:1711673453::
pub:C9148B36669E736DC80825A138EF85E19154A3DB:22:263:1731120454::r
uid:jane@example.com <Jane Doe>:1731120512::
"""


def test_pgp_index_parsing():
    keys = email_pgp.parse_index(INDEX)
    assert [k["created"] for k in keys] == ["2024-03-29", "2024-11-09"]
    assert keys[1]["revoked"] is True
    assert keys[0]["uids"][1] == "Jane Doe <jane.doe:old@example.org>"
    assert email_pgp.split_uid("Jane Doe (work) <jane@example.com>") == ("Jane Doe", "jane@example.com")
    assert email_pgp.split_uid("jane@example.com <Jane Doe>") == ("Jane Doe", "jane@example.com")
    assert email_pgp.split_uid("jane@example.com") == ("", "jane@example.com")


def test_pgp_module_rates_each_server():
    def handler(req):
        if req.url.host == "keyserver.ubuntu.com":
            return httpx.Response(200, text=INDEX)
        if req.url.host == "api.protonmail.ch":
            return httpx.Response(200, text="info:1:1\npub:AB:1:2048:1600000000::\nuid:jane@example.com <jane@example.com>:1600000000::\n")
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    res = email_pgp.PgpModule().run("jane@example.com", Settings(), client=client)
    by = {f.site: f for f in res.findings}
    assert set(by) == {"PGP keys: Proton", "PGP keys: keyserver.ubuntu.com"}
    assert by["PGP keys: Proton"].confidence == "high"
    assert by["PGP keys: Proton"].data["events"] == [{"date": "2020-09-13", "what": "Proton mailbox key created"}]
    ubuntu = by["PGP keys: keyserver.ubuntu.com"]
    assert ubuntu.confidence == "medium" and ubuntu.data["names"] == ["Jane Doe"]
    assert "jane.doe:old@example.org" in ubuntu.data["emails"]
    assert "also lists jane.doe:old@example.org" in ubuntu.summary

    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(502)))
    with pytest.raises(RuntimeError, match="No key server"):
        email_pgp.PgpModule().run("jane@example.com", Settings(), client=down)


# ---- pictures --------------------------------------------------------------------------

def _png(size=(600, 400), mode="RGBA") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, (200, 10, 10, 128) if mode == "RGBA" else (200, 10, 10)).save(buf, "PNG")
    return buf.getvalue()


def test_only_public_addresses_are_fetched():
    for ip in ("127.0.0.1", "10.1.2.3", "192.168.0.1", "169.254.169.254", "100.64.0.1", "::1",
               "fe80::1", "fc00::1", "::ffff:127.0.0.1", "0.0.0.0", "224.0.0.1", "not-an-ip"):
        assert not av.public_ip(ip), ip
    assert av.public_ip("140.82.112.3") and av.public_ip("2606:4700::1111")
    with pytest.raises(av.AvatarError):
        av.GuardedBackend().connect_tcp("localhost", 443)
    with pytest.raises(av.AvatarError):
        av.GuardedBackend().connect_tcp("169.254.169.254", 80)
    for url in ("file:///etc/passwd", "gopher://x.example/", "https://x.example:8443/a.png",
                "https://user:pw@x.example/a.png", "https:///a.png"):
        with pytest.raises(av.AvatarError):
            av.check_url(url)
    with pytest.raises(av.AvatarError):
        av.fetch_bytes("http://127.0.0.1/a.png")


def test_pictures_are_reencoded_small_jpegs():
    jpeg = av.to_jpeg(_png())
    img = Image.open(io.BytesIO(jpeg))
    assert img.format == "JPEG" and max(img.size) == av.SIZE
    for bad in (b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"GIF89a-not-really", b""):
        with pytest.raises(av.AvatarError):
            av.to_jpeg(bad)


def test_fetch_follows_redirects_and_caps_size(monkeypatch):
    """The real fetch path against a local server (the public-address check is relaxed for it)."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    png = _png((40, 40), "RGB")

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/hop":
                self.send_response(302)
                self.send_header("Location", "/pic.png")
                self.end_headers()
            elif self.path == "/loop":
                self.send_response(302)
                self.send_header("Location", "/loop")
                self.end_headers()
            elif self.path == "/pic.png":
                assert self.headers["Host"].startswith("localhost")
                self.send_response(200)
                self.send_header("Content-Length", str(len(png)))
                self.end_headers()
                self.wfile.write(png)
            elif self.path == "/huge":
                self.send_response(200)
                self.end_headers()
                try:
                    for _ in range(av.MAX_BYTES // 65536 + 2):
                        self.wfile.write(b"\0" * 65536)
                except OSError:
                    pass
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    monkeypatch.setattr(av, "check_url", lambda url: ("localhost", port))
    monkeypatch.setattr(av, "public_ip", lambda addr: True)
    try:
        base = f"http://localhost:{port}"
        assert av.fetch_bytes(base + "/hop") == png
        for path, msg in (("/loop", "redirects"), ("/huge", "too large"), ("/missing", "HTTP 404")):
            with pytest.raises(av.AvatarError, match=msg):
                av.fetch_bytes(base + path)
    finally:
        srv.shutdown()


def test_avatar_cache_remembers_hits_and_failures():
    calls = []

    def fetch(url):
        calls.append(url)
        if "bad" in url:
            raise av.AvatarError("HTTP 404")
        return _png((64, 64), "RGB")

    cache = av.AvatarCache(fetch=fetch)
    assert cache.get("https://x.example/a.png") == cache.get("https://x.example/a.png")
    for _ in range(2):
        with pytest.raises(av.AvatarError):
            cache.get("https://x.example/bad.png")
    assert calls == ["https://x.example/a.png", "https://x.example/bad.png"]


# ---- case page: pictures, timeline, picture route ---------------------------------------

class FakeProfiles(Module):
    name, label, kinds = "fake_profiles", "Fake profiles", ("email",)

    def run(self, query, settings):
        return ModuleResult(findings=[
            Finding(site="Duolingo: jane", url="https://www.duolingo.com/profile/jane", confidence="high",
                    data={"domain": "duolingo.com", "usernames": ["jane"], "phones": ["+1 757 555 0100"],
                          "avatars": ["https://cdn.example/a.png", "https://cdn.example/b.png"],
                          "events": [{"date": "2019-04-02", "what": "Duolingo account created"},
                                     {"date": "bad", "what": "skipped"}]}),
            Finding(site="Gravatar", url="https://gravatar.com/jane", confidence="high",
                    data={"domain": "gravatar.com", "avatars": ["https://cdn.example/a.png"]}),
        ], message="2 profiles")


class FakeBreach(Module):
    name, label, kinds = "xposedornot", "Breaches", ("email",)

    def run(self, query, settings):
        return ModuleResult(findings=[Finding(site="Adobe", confidence="high",
                                              data={"breach": "Adobe", "breach_date": "2013-10-04"})])


def test_case_shows_pictures_timeline_and_serves_pictures(settings):
    fetched = []

    def fetch(url):
        fetched.append(url)
        return _png((80, 80), "RGB")

    db = Database(":memory:")
    app = create_app(settings, db=db, modules=[FakeProfiles(), FakeBreach()], inline_jobs=True,
                     avatars=av.AvatarCache(fetch=fetch))
    with TestClient(app, base_url="https://testserver") as c:
        assert c.get("/api/avatars/1/0.jpg").status_code == 401  # login first
        login(c, settings.username)
        case_id = c.post("/api/search", json={"query": "jane@example.com"}).json()["case_id"]
        page = c.get(f"/api/cases/{case_id}").json()
        prof = page["profile"]
        assert [a["n"] for a in prof["avatars"]] == [0, 1]  # the Gravatar copy of a.png is not repeated
        fid = prof["avatars"][0]["finding_id"]
        assert [(e["date"], e["what"]) for e in prof["timeline"]] == [
            ("2013-10-04", "Email in a data breach"), ("2019-04-02", "Duolingo account created")]
        assert ["phone", "+17575550100"] in prof["pivots"]
        acct = next(n for n in page["graph"]["nodes"] if n["name"] == "Duolingo: jane")
        assert acct["avatar"] == [fid, 0]
        assert ["Duolingo account created", "2019-04-02"] in acct["props"]

        r = c.get(f"/api/avatars/{fid}/1.jpg")
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
        assert r.headers["cache-control"] == "no-store"
        assert fetched == ["https://cdn.example/b.png"]
        assert c.get(f"/api/avatars/{fid}/2.jpg").status_code == 404
        assert c.get("/api/avatars/999/0.jpg").status_code == 404
        export = c.get(f"/api/cases/{case_id}/export.json").json()
        assert len(export["timeline"]) == 2


def test_timeline_and_pictures_cover_linked_cases(settings):
    db = Database(":memory:")
    parent = db.create_case("email", "jane@example.com")
    child = db.create_case("username", "jane", parent)
    j1, j2 = db.create_job(parent, "a"), db.create_job(child, "b")
    db.add_findings(parent, j1, "a", [Finding(site="A", data={"events": [{"date": "2020-01-01", "what": "x"}]})])
    db.add_findings(child, j2, "b", [Finding(site="B", data={"avatars": ["https://cdn.example/c.png"],
                                                             "events": [{"date": "2018", "what": "y"}]})])
    prof = build_profile(db, parent)
    assert [e["date"] for e in prof.timeline] == ["2018", "2020-01-01"]
    assert [e["case_id"] for e in prof.timeline] == [child, parent]
    assert prof.avatars[0]["site"] == "B"
    assert json.dumps(prof.timeline)  # stays JSON-friendly for the API
