import pytest
from fastapi.testclient import TestClient

from edith.auth import hash_password
from edith.config import Settings
from edith.db import Database
from edith.modules import Finding, Module, ModuleResult
from edith.web import create_app

PASSWORD = "correct horse battery"


class FakeUsername(Module):
    name, label, kinds = "fake_user", "Fake username", ("username",)

    def run(self, query, settings):
        return ModuleResult(
            findings=[
                Finding(site="GitHub", url=f"https://github.com/{query}", confidence="medium",
                        data={"domain": "github.com", "names": ["Test Person"], "usernames": [query + "2"]}),
                Finding(site="Weak", url="https://weak.example", confidence="low", data={"domain": "weak.example"}),
            ],
            stats={"found": 2},
            message="Found on 2 of 2 sites",
        )


class FakeEmail(Module):
    name, label, kinds = "fake_email", "Fake email", ("email",)

    def run(self, query, settings):
        return ModuleResult(findings=[Finding(site="github.com", confidence="high", data={"domain": "github.com"})])


class Broken(Module):
    name, label, kinds = "broken", "Broken", ("username",)

    def run(self, query, settings):
        raise RuntimeError("site down")


class Disabled(Module):
    name, label, kinds = "disabled", "Disabled", ("email",)

    def enabled(self, settings):
        return False, "Off: no key"


@pytest.fixture
def settings(tmp_path):
    return Settings(password_hash=hash_password(PASSWORD), secret_key="x" * 40, db_path=str(tmp_path / "t.db"))


@pytest.fixture
def app(settings):
    return create_app(settings, db=Database(":memory:"),
                      modules=[FakeUsername(), FakeEmail(), Broken(), Disabled()], inline_jobs=True)


def csrf(c) -> str:
    """The CSRF token for this client's session; also set as a default header."""
    tok = c.get("/api/session").json()["csrf"]
    c.headers["x-csrf-token"] = tok
    return tok


def login(c, username: str, password: str = PASSWORD):
    csrf(c)
    r = c.post("/api/login", json={"username": username, "password": password})
    if r.status_code == 200:
        c.headers["x-csrf-token"] = r.json()["csrf"]
    return r


@pytest.fixture
def client(app):
    with TestClient(app, base_url="https://testserver") as c:
        yield c


@pytest.fixture
def authed(client, settings):
    assert login(client, settings.username).status_code == 200
    return client
