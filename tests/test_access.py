"""The engine refuses anything that didn't come through Cloudflare Access."""

import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from edith.access import AccessDenied, AccessVerifier
from edith.db import Database
from edith.web import create_app

from .conftest import FakeUsername, login

TEAM = "edith-test.cloudflareaccess.com"
AUD = "engine-aud"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeJwks:
    def get_signing_key_from_jwt(self, token):
        if jwt.get_unverified_header(token).get("kid") != "k1":
            raise jwt.PyJWKClientError("unknown kid")
        return SimpleNamespace(key=KEY.public_key())


def token(key=KEY, kid="k1", **claims):
    now = int(time.time())
    body = {"iss": f"https://{TEAM}", "aud": [AUD], "iat": now, "exp": now + 300, "common_name": "pages", **claims}
    return jwt.encode(body, key, algorithm="RS256", headers={"kid": kid})


@pytest.fixture
def verifier():
    return AccessVerifier(TEAM, AUD, jwks_client=FakeJwks())


def test_verifier(verifier):
    assert verifier.verify(token())["common_name"] == "pages"
    for bad in (None, "", "x.y.z", token(key=OTHER), token(kid="k9"), token(aud=["website-aud"]),
                token(iss="https://evil.cloudflareaccess.com"), token(exp=int(time.time()) - 600)):
        with pytest.raises(AccessDenied):
            verifier.verify(bad)


@pytest.fixture
def guarded(settings, verifier):
    app = create_app(settings, db=Database(":memory:"), modules=[FakeUsername()], inline_jobs=True, access=verifier)
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def test_engine_needs_access_token_before_login(guarded, settings):
    assert guarded.get("/healthz").status_code == 200  # the container's own health check
    r = guarded.get("/api/session")
    assert r.status_code == 403 and "Access" in r.json()["error"]
    guarded.headers["cf-access-jwt-assertion"] = token(aud=["website-aud"])
    assert guarded.get("/api/session").status_code == 403
    guarded.headers["cf-access-jwt-assertion"] = token()
    assert login(guarded, settings.username).status_code == 200
    assert guarded.post("/api/search", json={"query": "octo"}).json() == {"case_id": 1}
    # A valid EDITH session is not enough on its own.
    del guarded.headers["cf-access-jwt-assertion"]
    assert guarded.get("/api/cases").status_code == 403
