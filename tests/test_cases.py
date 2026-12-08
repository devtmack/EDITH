import dataclasses
import threading
import time

from fastapi.testclient import TestClient

from edith.db import Database
from edith.jobs import JobRunner
from edith.modules import Finding, Module, ModuleResult
from edith.web import create_app

from .conftest import login


def search(c, query, kind="auto", parent_id=None):
    return c.post("/api/search", json={"query": query, "kind": kind, "parent_id": parent_id})


def view(c, case_id):
    return c.get(f"/api/cases/{case_id}").json()


def findings(page):
    return [f for g in page["groups"] for f in g["items"]]


def test_username_case_runs_modules(authed):
    r = search(authed, "@octo")
    assert r.status_code == 200 and r.json() == {"case_id": 1}
    page = view(authed, 1)
    assert page["case"]["title"] == "octo" and not page["active"]
    assert {f["site"] for f in findings(page)} == {"GitHub", "Weak"}
    messages = {j["module"]: j["message"] for j in page["jobs"]}
    assert messages["fake_user"] == "Found on 2 of 2 sites"
    assert messages["broken"] == "RuntimeError: site down"  # a failing module doesn't break the case
    assert page["groups"][0]["label"] == "Fake username"
    data = authed.get("/api/cases/1/export.json").json()
    assert data["case"]["query"] == "octo"
    statuses = {j["module"]: j["status"] for j in data["jobs"]}
    assert statuses == {"fake_user": "done", "broken": "failed"}
    assert ["username", "octo2"] in data["pivots"]
    assert ["Test Person", 1] in data["identifiers"]["names"]


def test_email_case_and_skipped_module(authed):
    r = search(authed, "Person@Example.com")
    data = authed.get(f"/api/cases/{r.json()['case_id']}/export.json").json()
    assert data["case"]["kind"] == "email" and data["case"]["query"] == "person@example.com"
    statuses = {j["module"]: (j["status"], j["message"]) for j in data["jobs"]}
    assert statuses["disabled"] == ("skipped", "Off: no key")
    assert ["username", "person"] in data["pivots"]  # local part suggested as a username


def test_bad_input_rejected(authed):
    r = search(authed, "has space", kind="username")
    assert r.status_code == 400 and "Usernames" in r.json()["error"]
    r = search(authed, "not-an-email", kind="email")
    assert r.status_code == 400
    assert authed.get("/api/cases").json()["cases"] == []


def test_pivot_links_cases_and_corroborates(authed):
    search(authed, "person@example.com")              # case 1: email, github.com high
    search(authed, "person", kind="username", parent_id=1)  # case 2: username, github.com medium
    data = authed.get("/api/cases/2/export.json").json()
    assert {c["id"] for c in data["linked_cases"]} == {1, 2}
    assert "github.com" in data["corroborated_sites"]
    gh = next(f for f in data["findings"] if f["site"] == "GitHub")
    assert gh["confidence"] == "medium" and gh["effective_confidence"] == "high" and gh["corroborated"]
    weak = next(f for f in data["findings"] if f["site"] == "Weak")
    assert weak["effective_confidence"] == "low" and not weak["corroborated"]


def test_note_rerun_delete(authed):
    search(authed, "octo")
    authed.post("/api/cases/1/note", json={"note": "same avatar as case 4"})
    assert view(authed, 1)["case"]["note"] == "same avatar as case 4"
    r = authed.post("/api/cases/1/rerun")
    assert r.json() == {"case_id": 2}
    authed.post("/api/cases/1/delete")
    r = authed.get("/api/cases/1")
    assert r.status_code == 404 and r.json() == {"error": "No such case"}


def test_bad_query_is_not_echoed(authed):
    r = search(authed, "<b>x</b>", kind="username")
    assert r.status_code == 400  # rejected by validation, and never echoed back
    assert "<b>x</b>" not in r.text and r.headers["content-type"] == "application/json"


def test_name_case_offers_username_pivots_from_leads(settings):
    from fastapi.testclient import TestClient

    from edith.db import Database
    from edith.modules.leads import LeadsModule
    from edith.web import create_app

    app = create_app(settings, db=Database(":memory:"), modules=[LeadsModule()], inline_jobs=True)
    with TestClient(app, base_url="https://testserver") as c:
        login(c, settings.username)
        search(c, "John Smith")
        assert view(c, 1)["groups"][0]["label"] == "Search leads"
        data = c.get("/api/cases/1/export.json").json()
        assert data["case"]["kind"] == "name"
        assert ["username", "jsmith"] in data["pivots"]
        assert data["corroborated_sites"] == {} and data["identifiers"] == {}


def test_worker_survives_deleted_case(settings):
    db = Database(":memory:")
    runner = JobRunner(db, dataclasses.replace(settings, workers=1), [_Slow()])
    runner.start()
    try:
        case = db.create_case("username", "x")
        runner.submit_case(case, "username", "x")
        _Slow.started.wait(5)
        db.delete_case(case)
        _Slow.release.set()
        runner._q.join()
        later = db.create_case("username", "y")  # the one worker must still be there
        runner.submit_case(later, "username", "y")
        for _ in range(100):
            if db.jobs_for(later)[0]["status"] == "done":
                break
            time.sleep(0.05)
        assert db.jobs_for(later)[0]["status"] == "done"
    finally:
        runner.stop()


class _Slow(Module):
    name, label, kinds = "slow", "Slow", ("username",)
    started, release = threading.Event(), threading.Event()

    def run(self, query, settings):
        self.started.set()
        self.release.wait(5)
        return ModuleResult(findings=[Finding(site="S", url="https://s.example", confidence="low")])


def test_case_page_draws_link_graph(settings):
    class Accounts(Module):
        name, label, kinds = "accts", "Accounts", ("email",)

        def run(self, query, settings):
            return ModuleResult(findings=[
                Finding(site="GitHub", url="https://github.com/pat", confidence="high",
                        data={"domain": "github.com", "usernames": ["pat99"]}),
            ])

    class Breaches(Module):
        name, label, kinds = "xposedornot", "Breaches", ("email",)

        def run(self, query, settings):
            return ModuleResult(findings=[
                Finding(site="Canva", confidence="medium",
                        data={"breach": "Canva", "breach_date": "2019-05-24", "data_classes": ["Emails"]}),
            ])

    app = create_app(settings, db=Database(":memory:"), modules=[Accounts(), Breaches()], inline_jobs=True)
    with TestClient(app, base_url="https://testserver") as c:
        login(c, settings.username)
        search(c, "pat@example.com")
        page = view(c, 1)
    g = page["graph"]
    names = {n["name"] for n in g["nodes"]}
    assert g["nodes"][0]["id"] == "n0" and g["nodes"][0]["root"]
    assert {"pat@example.com", "GitHub", "pat99", "Canva"} <= names
    ids = {n["id"] for n in g["nodes"]}
    assert g["edges"] and all(e["a"] in ids and e["b"] in ids and "x1" in e for e in g["edges"])
    assert g["breaches"] == 1 and g["accounts"] == 1
    assert [y for y, n, _ in page["years"] if n] == [2019]
    pat99 = next(n for n in g["nodes"] if n["name"] == "pat99")
    assert pat99["pivot"] == ["username", "pat99"]
