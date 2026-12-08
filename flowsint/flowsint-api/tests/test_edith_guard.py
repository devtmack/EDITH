"""EDITH's locks on the API (app/edith_guard.py). No network: Access keys come from
a local RSA key, not Cloudflare."""

import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jose import jwk, jwt

from app import edith_guard
from app.edith_guard import AccessDenied, AccessVerifier, LoginThrottle

TEAM, AUD = "edith-test.cloudflareaccess.com", "engine-aud"
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PEM = _KEY.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
)
_PUB = jwk.construct(
    _KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ),
    "RS256",
).to_dict()
_PUB["kid"] = "k1"


def token(**claims):
    now = int(time.time())
    body = {
        "iss": f"https://{TEAM}",
        "aud": [AUD],
        "iat": now,
        "exp": now + 600,
        **claims,
    }
    return jwt.encode(body, _PEM, algorithm="RS256", headers={"kid": "k1"})


def verifier():
    return AccessVerifier(TEAM, AUD, fetch_keys=lambda: [_PUB])


def make_app(access=None, throttle=None):
    app = FastAPI()

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/api/auth/token")
    def login(ok: bool = False):
        if not ok:
            from fastapi import HTTPException

            raise HTTPException(400, "Incorrect email or password")
        return {"access_token": "t"}

    @app.post("/api/auth/register")
    def register():
        return {"made": True}

    @app.post("/api/chats/x")
    def chat():
        return {"ok": True}

    @app.get("/api/sketches")
    def sketches():
        return []

    edith_guard.install(app, verifier=access, throttle=throttle)
    return TestClient(app)


def test_access_token_checks():
    v = verifier()
    assert v.verify(token())["iss"] == f"https://{TEAM}"
    for bad in (
        token(aud=["other"]),
        token(iss="https://evil.cloudflareaccess.com"),
        token(exp=int(time.time()) - 3600),
        "",
        "a.b.c",
    ):
        with pytest.raises(AccessDenied):
            v.verify(bad)


def test_requests_without_access_are_refused_except_health():
    c = make_app(access=verifier())
    assert c.get("/health").status_code == 200
    assert c.get("/api/sketches").status_code == 403
    assert (
        c.get("/api/sketches", headers={"cf-access-jwt-assertion": token()}).status_code
        == 200
    )


def test_signup_closed_and_chat_off(monkeypatch):
    monkeypatch.delenv("EDITH_ALLOW_REGISTER", raising=False)
    monkeypatch.delenv("EDITH_ALLOW_CHAT", raising=False)
    c = make_app()
    assert c.post("/api/auth/register").status_code == 403
    assert c.post("/api/chats/x").status_code == 403
    monkeypatch.setenv("EDITH_ALLOW_REGISTER", "1")
    assert c.post("/api/auth/register").status_code == 200


def test_login_throttle_locks_after_five_failures_and_resets_on_success():
    t = LoginThrottle(limit=5, window=300)
    c = make_app(throttle=t)
    for _ in range(5):
        assert c.post("/api/auth/token").status_code == 400
    assert (
        c.post("/api/auth/token?ok=true").status_code == 429
    )  # locked, even with the right password
    t.reset()
    assert c.post("/api/auth/token?ok=true").status_code == 200


def test_login_throttle_is_per_address_with_a_global_fallback():
    t = LoginThrottle(limit=5, window=300, global_limit=12)
    c = make_app(throttle=t)
    bad = {"cf-connecting-ip": "203.0.113.9"}
    owner = {"cf-connecting-ip": "198.51.100.7"}
    for _ in range(5):
        assert c.post("/api/auth/token", headers=bad).status_code == 400
    assert c.post("/api/auth/token?ok=true", headers=bad).status_code == 429
    # someone else's failures don't lock the owner out
    assert c.post("/api/auth/token?ok=true", headers=owner).status_code == 200
    # rotating addresses hits the global backstop
    for i in range(7):
        c.post("/api/auth/token", headers={"cf-connecting-ip": f"192.0.2.{i}"})
    assert c.post("/api/auth/token?ok=true", headers=owner).status_code == 429


def test_docs_hidden_and_headers_set():
    c = make_app()
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert c.get(path).status_code == 404
    r = c.get("/api/sketches")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "default-src 'none'" in r.headers["content-security-policy"]


def test_sign_ins_last_twelve_hours():
    from flowsint_core.core import auth

    make_app()
    assert auth.ACCESS_TOKEN_EXPIRE_MINUTES == 12 * 60


def test_half_set_access_settings_fail_closed(monkeypatch):
    monkeypatch.setenv("EDITH_ACCESS_TEAM_DOMAIN", TEAM)
    monkeypatch.delenv("EDITH_ACCESS_AUD", raising=False)
    with pytest.raises(RuntimeError):
        edith_guard.access_verifier()
