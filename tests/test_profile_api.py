"""Tests for the saved-people API: the routes, their locks, and the store behind them."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from edith.db import Database
from edith.profiles import ProfileStore
from edith.profiles.crypto import decode_key, generate_key
from edith.web import create_app

from .conftest import FakeEmail, FakeUsername, login


def make_app(settings, profiles=None):
    return create_app(
        settings,
        db=Database(":memory:"),
        modules=[FakeUsername(), FakeEmail()],
        inline_jobs=True,
        profiles=profiles,
    )


@pytest.fixture
def store(tmp_path):
    s = ProfileStore(str(tmp_path / "profiles.db"), decode_key(generate_key()))
    yield s
    s.close()


@pytest.fixture
def people(settings, store):
    app = make_app(settings, store)
    with TestClient(app, base_url="https://testserver") as c:
        assert login(c, settings.username).status_code == 200
        yield c


def new_person(c, label="Subject One", notes=""):
    r = c.post("/api/profiles", json={"label": label, "notes": notes})
    assert r.status_code == 200, r.text
    return r.json()["profile_id"]


def person(c, pid):
    r = c.get(f"/api/profiles/{pid}")
    assert r.status_code == 200, r.text
    return r.json()


def add_ident(c, pid, kind, value):
    r = c.post(f"/api/profiles/{pid}/identifiers", json={"kind": kind, "value": value})
    assert r.status_code == 200, r.text
    return r.json()["identifier_id"]


def ident_named(page, value):
    for i in page["profile"]["identifiers"]:
        if i["value"] == value:
            return i
    raise AssertionError(f"{value} not on profile: {[i['value'] for i in page['profile']['identifiers']]}")


# ---- locks and the off switch -----------------------------------------------------


def test_profiles_off_without_a_key(settings):
    with TestClient(make_app(settings), base_url="https://testserver") as c:
        assert login(c, settings.username).status_code == 200
        meta = c.get("/api/meta").json()
        assert meta["profiles"]["on"] is False and "EDITH_PROFILE_KEY" in meta["profiles"]["reason"]
        assert "username" in meta["profile_kinds"]
        r = c.get("/api/profiles")
        assert r.status_code == 503 and "EDITH_PROFILE_KEY" in r.json()["error"]


def test_a_wrong_key_turns_profiles_off_but_not_searches(settings, tmp_path, monkeypatch):
    path = str(tmp_path / "elsewhere.db")
    store = ProfileStore(path, decode_key(generate_key()))
    store.create_profile("Someone")
    store.close()
    monkeypatch.setenv("EDITH_PROFILE_KEY", generate_key())  # a different key
    monkeypatch.setenv("EDITH_PROFILE_DB_PATH", path)
    with TestClient(make_app(settings), base_url="https://testserver") as c:
        assert login(c, settings.username).status_code == 200
        assert c.get("/api/profiles").status_code == 503
        assert "not the key" in c.get("/api/meta").json()["profiles"]["reason"]
        assert c.post("/api/search", json={"query": "octo"}).status_code == 200


def test_login_required(settings, store):
    with TestClient(make_app(settings, store), base_url="https://testserver") as c:
        assert c.get("/api/profiles").status_code == 401


def test_csrf_required(people):
    tok = people.headers.pop("x-csrf-token")
    assert people.post("/api/profiles", json={"label": "x"}).status_code == 403
    people.headers["x-csrf-token"] = tok
    assert people.post("/api/profiles", json={"label": "x"}).status_code == 200


# ---- people -----------------------------------------------------------------------


def test_create_list_read_edit_delete(people):
    pid = new_person(people, "Jordan Doe", "met at the conference")
    listed = people.get("/api/profiles").json()["profiles"]
    assert [(p["id"], p["label"], p["identifiers"]) for p in listed] == [(pid, "Jordan Doe", 0)]

    page = person(people, pid)
    assert page["profile"]["notes"] == "met at the conference"
    assert page["links"] == [] and page["outside"] == []

    assert people.post(f"/api/profiles/{pid}", json={"label": "J. Doe", "notes": ""}).status_code == 200
    assert person(people, pid)["profile"]["label"] == "J. Doe"

    assert people.post(f"/api/profiles/{pid}", json={"label": ""}).status_code == 400  # labels aren't optional
    assert people.post(f"/api/profiles/{pid}/delete").status_code == 200
    assert people.get(f"/api/profiles/{pid}").status_code == 404


def test_identifiers_marks_and_sharing(people):
    one = new_person(people, "One")
    iid = add_ident(people, one, "email", "Person@Example.com")
    assert ident_named(person(people, one), "person@example.com")["confirm"] == "unset"

    assert people.post(f"/api/profiles/{one}/identifiers/{iid}/confirm", json={"state": "yes"}).status_code == 200
    marked = ident_named(person(people, one), "person@example.com")
    assert marked["confirm"] == "yes" and marked["confirmed_at"]

    assert people.post(f"/api/profiles/{one}/identifiers/{iid}/confirm", json={"state": "sometimes"}).status_code == 400
    assert people.post(f"/api/profiles/{one}/identifiers/nope/confirm", json={"state": "yes"}).status_code == 404

    # the same email on a second person: one identifier, two profiles, each with its own mark
    two = new_person(people, "Two")
    assert add_ident(people, two, "email", "person@example.com") == iid
    assert person(people, one)["profile"]["identifiers"][0]["shared_with"] == [two]
    assert ident_named(person(people, two), "person@example.com")["confirm"] == "unset"
    assert people.post(f"/api/profiles/{two}/identifiers/{iid}/remove").status_code == 200
    assert person(people, one)["profile"]["identifiers"][0]["shared_with"] == []


def test_bad_identifier_rejected(people):
    pid = new_person(people)
    r = people.post(f"/api/profiles/{pid}/identifiers", json={"kind": "email", "value": "not-an-email"})
    assert r.status_code == 400 and "email" in r.json()["error"].lower()
    assert people.post(f"/api/profiles/{pid}/identifiers", json={"kind": "shoe", "value": "x"}).status_code == 400


def test_facts(people):
    pid = new_person(people)
    r = people.post(f"/api/profiles/{pid}/facts", json={"attribute": "location", "value": "Portland, OR"})
    assert r.status_code == 200
    fid = r.json()["fact_id"]
    assert people.post(f"/api/profiles/{pid}/facts", json={"attribute": "Bad Attribute", "value": "x"}).status_code == 400
    assert people.post(f"/api/profiles/{pid}/facts/{fid}/confirm", json={"state": "maybe"}).status_code == 200
    fact = person(people, pid)["profile"]["facts"][0]
    assert (fact["attribute"], fact["value"], fact["confirm"]) == ("location", "Portland, OR", "maybe")
    assert people.post(f"/api/profiles/{pid}/facts/{fid}/delete").status_code == 200
    assert person(people, pid)["profile"]["facts"] == []


def test_links_graph_and_outside(people):
    pid = new_person(people)
    user = add_ident(people, pid, "username", "octocat")
    left = person(people, pid)["profile"]["identifiers"][0]["id"]
    assert left == user

    # link to an identifier that isn't on this profile yet
    other = new_person(people, "Other")
    ip = add_ident(people, other, "ip", "203.0.113.9")
    r = people.post(f"/api/profiles/{pid}/links", json={"a": user, "b": ip, "relation": "logged_in_from"})
    assert r.status_code == 200
    lid = r.json()["link_id"]

    page = person(people, pid)
    assert [(ln["relation"], {ln["a"]["value"], ln["b"]["value"]}) for ln in page["links"]] == [
        ("logged_in_from", {"octocat", "203.0.113.9"})]
    assert [o["id"] for o in page["outside"]] == [ip]

    assert people.post(f"/api/profiles/links/{lid}/confirm", json={"state": "yes"}).status_code == 200
    assert person(people, pid)["links"][0]["confirm"] == "yes"
    assert people.post(f"/api/profiles/{pid}/links", json={"a": user, "b": user, "relation": "x"}).status_code == 400
    assert people.post(f"/api/profiles/{pid}/links", json={"a": user, "b": ip, "relation": "Not Valid"}).status_code == 400
    assert people.post(f"/api/profiles/links/{lid}/delete").status_code == 200
    assert person(people, pid)["links"] == []


def test_merge(people):
    keep, drop = new_person(people, "Keep", "first"), new_person(people, "Drop", "second")
    a = add_ident(people, keep, "username", "octocat")
    add_ident(people, drop, "username", "octocat")  # already there: sources combine
    add_ident(people, drop, "email", "octo@example.com")
    people.post(f"/api/profiles/{keep}/identifiers/{a}/confirm", json={"state": "yes"})

    assert people.post("/api/profiles/merge", json={"keep": keep, "drop": drop}).status_code == 200
    merged = person(people, keep)
    assert {i["value"] for i in merged["profile"]["identifiers"]} == {"octocat", "octo@example.com"}
    assert ident_named(merged, "octocat")["confirm"] == "yes"  # the stronger mark survives
    assert merged["profile"]["notes"] == "first\n\nsecond"
    assert people.get(f"/api/profiles/{drop}").status_code == 404
    assert people.post("/api/profiles/merge", json={"keep": keep, "drop": keep}).status_code == 400


def test_match_reads_back_a_saved_identifier(people):
    pid = new_person(people)
    add_ident(people, pid, "username", "OctoCat")
    people.post(f"/api/profiles/{pid}/identifiers/{person(people, pid)['profile']['identifiers'][0]['id']}/confirm",
                json={"state": "yes"})
    r = people.get("/api/profiles/match", params={"kind": "username", "value": "@octocat"})
    assert r.status_code == 200
    assert r.json()["profiles"] == [{"id": pid, "label": "Subject One", "confirm": "yes"}]
    assert people.get("/api/profiles/match", params={"kind": "email", "value": "no@example.com"}).json() == {
        "profiles": []}


# ---- saving a case into a person --------------------------------------------------


def test_save_case_creates_a_person_and_ingests(people):
    people.post("/api/search", json={"query": "octo"})
    r = people.post("/api/cases/1/save", json={"label": "Octo Person"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] is True
    pid = body["profile_id"]
    assert body["report"]["identifiers"] >= 3 and body["report"]["links"] >= 2

    page = person(people, pid)
    values = {i["value"] for i in page["profile"]["identifiers"]}
    assert {"octo", "octo2", "Test Person", "github.com:octo"} <= values
    assert all(i["confirm"] == "unset" for i in page["profile"]["identifiers"])
    assert [p["id"] for p in people.get("/api/cases/1").json()["saved_profiles"]] == [pid]

    # saving again into the same person doesn't duplicate anything
    before = len(page["profile"]["identifiers"])
    again = people.post("/api/cases/1/save", json={"profile_id": pid}).json()
    assert again["created"] is False
    assert len(person(people, pid)["profile"]["identifiers"]) == before


def test_save_case_keeps_a_no_mark(people):
    people.post("/api/search", json={"query": "octo"})
    pid = people.post("/api/cases/1/save", json={}).json()["profile_id"]
    iid = ident_named(person(people, pid), "octo2")["id"]
    people.post(f"/api/profiles/{pid}/identifiers/{iid}/confirm", json={"state": "no"})
    people.post("/api/cases/1/save", json={"profile_id": pid})
    assert ident_named(person(people, pid), "octo2")["confirm"] == "no"


def test_save_rejects_a_photo_case(people):
    people.app.state.db.create_case("image", "a" * 64)
    r = people.post("/api/cases/1/save", json={})
    assert r.status_code == 400 and "saved to a person" in r.json()["error"]


def test_save_unknown_profile(people):
    people.post("/api/search", json={"query": "octo"})
    assert people.post("/api/cases/1/save", json={"profile_id": "nope"}).status_code == 404


def test_nothing_personal_is_readable_in_the_file(people, tmp_path):
    pid = new_person(people, "Hidden Label", "a private note")
    add_ident(people, pid, "email", "hidden@example.com")
    people.post(f"/api/profiles/{pid}/facts", json={"attribute": "employer", "value": "Acme Corp"})
    blobs = b""
    for p in Path(tmp_path).glob("profiles.db*"):
        blobs += p.read_bytes()
    for secret in (b"Hidden Label", b"a private note", b"hidden@example.com", b"Acme Corp"):
        assert secret not in blobs, secret
