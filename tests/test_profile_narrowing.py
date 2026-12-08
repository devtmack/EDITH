"""Narrowing: your yes/no/maybe marks decide which saved people a search could be."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from edith.db import Database
from edith.inputs import InvalidQuery
from edith.modules import Finding
from edith.profiles import ProfileStore, Source, generate_key
from edith.profiles.crypto import decode_key
from edith.profiles.ingest import candidates_for_case
from edith.web import create_app

from .conftest import FakeEmail, FakeUsername, login

KEY = decode_key(generate_key())


@pytest.fixture
def store(tmp_path):
    s = ProfileStore(str(tmp_path / "profiles.db"), KEY)
    yield s
    s.close()


def ids(group):
    return [c.profile.id for c in group]


def person_with(store, label, *idents, confirm=None):
    pid = store.create_profile(label)
    out = [store.add_identifier(pid, k, v, Source(module="manual"), confirm=confirm) for k, v in idents]
    return pid, out


def test_nobody_saved(store):
    found = store.candidates("email", "nobody@example.com")
    assert found.confirmed == found.possible == found.ruled_out == []


def test_bad_search_term_is_an_error_not_an_empty_list(store):
    with pytest.raises(InvalidQuery):
        store.candidates("email", "not an email")


def test_yes_pins_no_rules_out_rest_possible(store):
    yes, [y] = person_with(store, "Yes", ("email", "t@example.com"))
    store.set_identifier_confirm(yes, y, "yes")
    no, [n] = person_with(store, "No", ("email", "t@example.com"))
    store.set_identifier_confirm(no, n, "no")
    unset, _ = person_with(store, "Unset", ("email", "t@example.com"))
    maybe, [m] = person_with(store, "Maybe", ("email", "t@example.com"))
    store.set_identifier_confirm(maybe, m, "maybe")

    found = store.candidates("email", "T@Example.com")
    assert ids(found.confirmed) == [yes]
    assert ids(found.possible) == [maybe, unset]  # maybe ranks above unset
    assert ids(found.ruled_out) == [no]
    assert found.ruled_out[0].confirm == "no" and found.ruled_out[0].against == 1
    assert found.confirmed[0].shared_yes == 1


def test_unmarking_brings_a_person_back(store):
    pid, [iid] = person_with(store, "P", ("username", "octo"))
    store.set_identifier_confirm(pid, iid, "no")
    assert ids(store.candidates("username", "octo").ruled_out) == [pid]
    store.set_identifier_confirm(pid, iid, "unset")
    assert ids(store.candidates("username", "octo").possible) == [pid]


def test_case_context_finds_and_ranks_people(store):
    # holds the searched term plus two more case identifiers
    strong, _ = person_with(store, "Strong", ("username", "octo"), ("email", "o@example.com"),
                            ("name", "Test Person"))
    # holds the searched term only
    weak, _ = person_with(store, "Weak", ("username", "octo"))
    # doesn't hold the searched term but shares a case identifier
    side, _ = person_with(store, "Side", ("email", "o@example.com"))
    # shares only identifiers that are marked no: ruled out
    gone, [g] = person_with(store, "Gone", ("name", "Test Person"))
    store.set_identifier_confirm(gone, g, "no")
    # unrelated
    person_with(store, "Other", ("username", "someoneelse"))

    context = [("email", "o@example.com"), ("name", "Test Person"), ("email", "bad value"), ("username", "OCTO")]
    found = store.candidates("username", "octo", context)
    assert found.confirmed == []
    assert ids(found.possible) == [strong, weak, side]
    assert [c.confirm for c in found.possible] == ["unset", "unset", ""]
    assert found.possible[0].shared == 3 and found.possible[1].shared == 1
    assert ids(found.ruled_out) == [gone]


def test_a_no_on_another_identifier_does_not_count_as_support(store):
    clean, _ = person_with(store, "Clean", ("username", "octo"), ("email", "o@example.com"))
    doubt, [_, e] = person_with(store, "Doubt", ("username", "octo"), ("email", "o@example.com"))
    store.set_identifier_confirm(doubt, e, "no")
    found = store.candidates("username", "octo", [("email", "o@example.com")])
    assert ids(found.possible) == [clean, doubt]
    assert found.possible[1].against == 1 and found.possible[1].shared == 1


def test_overlap_first_then_yes_marks_break_ties(store):
    marked, [_, e] = person_with(store, "Marked", ("username", "octo"), ("email", "o@example.com"))
    store.set_identifier_confirm(marked, e, "yes")
    plain, _ = person_with(store, "Plain", ("username", "octo"), ("email", "o@example.com"))
    wide, _ = person_with(store, "Wide", ("username", "octo"), ("email", "o@example.com"), ("name", "Test Person"))
    found = store.candidates("username", "octo", [("email", "o@example.com"), ("name", "Test Person")])
    assert ids(found.possible) == [wide, marked, plain]


def test_candidates_for_case_uses_linked_cases_and_findings(store):
    db = Database(":memory:")
    cid = db.create_case("username", "johndoe123")
    job = db.create_job(cid, "maigret")
    db.add_findings(cid, job, "maigret", [
        Finding(site="GitHub", url="https://github.com/johndoe123", confidence="high",
                data={"domain": "github.com", "names": ["John Doe"], "emails": ["jd@example.com"]}),
    ])
    db.create_case("email", "linked@example.com", parent_id=cid)
    by_name, _ = person_with(store, "By name", ("name", "John Doe"))
    by_link, _ = person_with(store, "By link", ("email", "linked@example.com"))
    by_email, _ = person_with(store, "By email", ("email", "jd@example.com"))
    found = candidates_for_case(store, db, cid)
    assert set(ids(found.possible)) == {by_name, by_link, by_email}
    assert candidates_for_case(store, db, 999).possible == []


def test_ruled_out_values_are_not_in_the_file(store, tmp_path):
    pid, [iid] = person_with(store, "Secret Label", ("email", "hidden@example.com"))
    store.set_identifier_confirm(pid, iid, "no")
    store.candidates("email", "hidden@example.com")
    raw = (tmp_path / "profiles.db").read_bytes()
    assert b"hidden@example.com" not in raw and b"Secret Label" not in raw


# ---- API ---------------------------------------------------------------------------


@pytest.fixture
def people(settings, store):
    app = create_app(settings, db=Database(":memory:"), modules=[FakeUsername(), FakeEmail()],
                     inline_jobs=True, profiles=store)
    with TestClient(app, base_url="https://testserver") as c:
        assert login(c, settings.username).status_code == 200
        yield c


def test_candidates_route(people, store):
    pid, [iid] = person_with(store, "Octo", ("username", "octo"))
    r = people.get("/api/profiles/candidates", params={"kind": "username", "value": "octo"})
    assert r.status_code == 200, r.text
    assert [c["id"] for c in r.json()["possible"]] == [pid]
    store.set_identifier_confirm(pid, iid, "no")
    body = people.get("/api/profiles/candidates", params={"kind": "username", "value": "octo"}).json()
    assert body["possible"] == [] and [c["id"] for c in body["ruled_out"]] == [pid]
    assert set(body["ruled_out"][0]) == {"id", "label", "confirm", "shared", "shared_yes", "against", "sources"}


def test_candidates_route_rejects_bad_values(people):
    r = people.get("/api/profiles/candidates", params={"kind": "email", "value": "nope"})
    assert r.status_code == 400
    assert "nope" not in r.text


def test_case_page_lists_candidates(people, store):
    people.post("/api/search", json={"query": "octo"})
    # FakeUsername reports "Test Person" and "octo2"
    via_name, _ = person_with(store, "Via name", ("name", "Test Person"))
    pinned, [p] = person_with(store, "Pinned", ("username", "octo"))
    store.set_identifier_confirm(pinned, p, "yes")
    c = people.get("/api/cases/1").json()["candidates"]
    assert [x["id"] for x in c["confirmed"]] == [pinned]
    assert [x["id"] for x in c["possible"]] == [via_name]
    assert c["ruled_out"] == []


def test_candidates_route_off_without_a_key(settings):
    app = create_app(settings, db=Database(":memory:"), modules=[FakeUsername()], inline_jobs=True, profiles=None)
    with TestClient(app, base_url="https://testserver") as c:
        assert login(c, settings.username).status_code == 200
        assert c.get("/api/profiles/candidates", params={"kind": "username", "value": "x"}).status_code == 503
