from edith.auth import LoginThrottle, hash_password, verify_password

from .conftest import PASSWORD, csrf, login


def test_hash_roundtrip():
    h = hash_password("hunter2hunter2")
    assert h.startswith("scrypt$")
    assert verify_password("hunter2hunter2", h)
    assert not verify_password("wrong", h)
    assert not verify_password("x", "garbage")


def test_throttle_locks_after_limit():
    t = LoginThrottle(limit=2, window=60)
    assert not t.locked()
    t.fail(); t.fail()
    assert t.locked()
    t.reset()
    assert not t.locked()


def test_api_needs_login(client):
    r = client.get("/api/cases")
    assert r.status_code == 401 and r.json() == {"error": "Login required"}
    assert client.get("/api/cases/1").status_code == 401
    assert client.get("/api/meta").status_code == 401
    assert client.get("/api/images/" + "a" * 64 + ".jpg").status_code == 401
    csrf(client)
    assert client.post("/api/search", json={"query": "x"}).status_code == 401
    assert client.get("/healthz").json() == {"ok": True}


def test_engine_serves_no_pages(client):
    for path in ("/", "/login", "/static/style.css", "/cases/1"):
        assert client.get(path, follow_redirects=False).status_code in (401, 404), path


def test_bad_password_and_csrf(client, settings):
    r = login(client, settings.username, "nope")
    assert r.status_code == 401 and r.json()["error"] == "Wrong username or password."
    client.headers["x-csrf-token"] = "forged"
    r = client.post("/api/login", json={"username": settings.username, "password": PASSWORD})
    assert r.status_code == 403
    del client.headers["x-csrf-token"]
    r = client.post("/api/login", json={"username": settings.username, "password": PASSWORD})
    assert r.status_code == 403


def test_lockout(client, settings):
    for _ in range(5):
        login(client, settings.username, "nope")
    assert login(client, settings.username).status_code == 429


def test_login_and_logout(authed):
    r = authed.get("/api/session")
    assert r.json()["user"] == "tyler"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert authed.get("/api/meta").json()["text_kinds"] == ["username", "email", "phone", "name"]
    assert authed.post("/api/logout").status_code == 200
    assert authed.get("/api/cases").status_code == 401


def test_csrf_needed_after_login(authed):
    tok = authed.headers.pop("x-csrf-token")
    assert authed.post("/api/search", json={"query": "octo"}).status_code == 403
    authed.headers["x-csrf-token"] = tok
    assert authed.post("/api/search", json={"query": "octo"}).status_code == 200


def test_login_rotates_csrf(client, settings):
    before = csrf(client)
    after = login(client, settings.username).json()["csrf"]
    assert before != after


def test_config_problems_block_start():
    import pytest

    from edith.config import Settings
    from edith.web import create_app

    with pytest.raises(RuntimeError):
        create_app(Settings())


def test_non_ascii_username_is_just_wrong(client):
    assert login(client, "tylér", "x").status_code == 401


def test_access_settings_must_come_in_pairs():
    from edith.config import Settings
    from edith.auth import hash_password

    s = Settings(password_hash=hash_password("x" * 12), secret_key="x" * 40, access_team_domain="t.cloudflareaccess.com")
    assert any("EDITH_ACCESS" in p for p in s.problems())
