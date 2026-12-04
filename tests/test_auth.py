from edith.auth import LoginThrottle, hash_password, verify_password

from .conftest import PASSWORD, csrf_from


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


def test_pages_need_login(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert client.get("/cases/1", follow_redirects=False).status_code == 303
    assert client.post("/search", data={"query": "x"}).status_code == 401
    assert client.get("/healthz").json() == {"ok": True}


def test_bad_password_and_csrf(client, settings):
    tok = csrf_from(client.get("/login").text)
    r = client.post("/login", data={"username": settings.username, "password": "nope", "csrf": tok})
    assert r.status_code == 401
    r = client.post("/login", data={"username": settings.username, "password": PASSWORD, "csrf": "forged"})
    assert r.status_code == 403


def test_lockout(client, settings):
    tok = csrf_from(client.get("/login").text)
    for _ in range(5):
        client.post("/login", data={"username": settings.username, "password": "nope", "csrf": tok})
    r = client.post("/login", data={"username": settings.username, "password": PASSWORD, "csrf": tok})
    assert r.status_code == 429


def test_login_and_logout(authed):
    r = authed.get("/")
    assert "New search" in r.text
    assert r.headers["referrer-policy"] == "no-referrer"
    authed.post("/logout", data={"csrf": csrf_from(r.text)})
    assert authed.get("/", follow_redirects=False).status_code == 303


def test_config_problems_block_start():
    import pytest

    from edith.config import Settings
    from edith.web import create_app

    with pytest.raises(RuntimeError):
        create_app(Settings())


def test_non_ascii_username_is_just_wrong(client):
    tok = csrf_from(client.get("/login").text)
    r = client.post("/login", data={"username": "tylér", "password": "x", "csrf": tok})
    assert r.status_code == 401
