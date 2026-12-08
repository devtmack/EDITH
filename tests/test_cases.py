import dataclasses
import threading
import time

from fastapi.testclient import TestClient

from edith.db import Database
from edith.jobs import JobRunner
from edith.modules import Finding, Module, ModuleResult
from edith.web import create_app

from .conftest import PASSWORD, csrf_from


def search(c, query, kind="auto", parent_id=None):
    tok = csrf_from(c.get("/").text)
    data = {"query": query, "kind": kind, "csrf": tok}
    if parent_id:
        data["parent_id"] = parent_id
    return c.post("/search", data=data)


def test_username_case_runs_modules(authed):
    r = search(authed, "@octo")
    assert r.status_code == 200 and r.url.path == "/cases/1"
    page = r.text
    assert "octo" in page and "GitHub" in page
    assert "Found on 2 of 2 sites" in page
    assert "RuntimeError: site down" in page  # a failing module doesn't break the case
    data = authed.get("/cases/1/export.json").json()
    assert data["case"]["query"] == "octo"
    statuses = {j["module"]: j["status"] for j in data["jobs"]}
    assert statuses == {"fake_user": "done", "broken": "failed"}
    assert ["username", "octo2"] in data["pivots"]
    assert ["Test Person", 1] in data["identifiers"]["names"]


def test_email_case_and_skipped_module(authed):
    r = search(authed, "Person@Example.com")
    data = authed.get(r.url.path + "/export.json").json()
    assert data["case"]["kind"] == "email" and data["case"]["query"] == "person@example.com"
    statuses = {j["module"]: (j["status"], j["message"]) for j in data["jobs"]}
    assert statuses["disabled"] == ("skipped", "Off: no key")
    assert ["username", "person"] in data["pivots"]  # local part suggested as a username


def test_bad_input_rejected(authed):
    r = search(authed, "has space", kind="username")
    assert r.status_code == 400
    r = search(authed, "not-an-email", kind="email")
    assert r.status_code == 400


def test_pivot_links_cases_and_corroborates(authed):
    search(authed, "person@example.com")              # case 1: email, github.com high
    search(authed, "person", kind="username", parent_id=1)  # case 2: username, github.com medium
    data = authed.get("/cases/2/export.json").json()
    assert {c["id"] for c in data["linked_cases"]} == {1, 2}
    assert "github.com" in data["corroborated_sites"]
    gh = next(f for f in data["findings"] if f["site"] == "GitHub")
    assert gh["confidence"] == "medium" and gh["effective_confidence"] == "high" and gh["corroborated"]
    weak = next(f for f in data["findings"] if f["site"] == "Weak")
    assert weak["effective_confidence"] == "low" and not weak["corroborated"]


def test_note_rerun_delete(authed):
    search(authed, "octo")
    tok = csrf_from(authed.get("/cases/1").text)
    authed.post("/cases/1/note", data={"note": "same avatar as case 4", "csrf": tok})
    assert "same avatar as case 4" in authed.get("/cases/1").text
    r = authed.post("/cases/1/rerun", data={"csrf": tok})
    assert r.url.path == "/cases/2"
    authed.post("/cases/1/delete", data={"csrf": tok})
    assert authed.get("/cases/1").status_code == 404


def test_html_is_escaped(authed):
    r = search(authed, "<b>x</b>", kind="username")
    assert r.status_code == 400  # rejected by validation, and never echoed raw
    assert "<b>x</b>" not in r.text


def test_name_case_offers_username_pivots_from_leads(settings):
    from fastapi.testclient import TestClient

    from edith.db import Database
    from edith.modules.leads import LeadsModule
    from edith.web import create_app

    from .conftest import PASSWORD

    app = create_app(settings, db=Database(":memory:"), modules=[LeadsModule()], inline_jobs=True)
    with TestClient(app, base_url="https://testserver") as c:
        tok = csrf_from(c.get("/login").text)
        c.post("/login", data={"username": settings.username, "password": PASSWORD, "csrf": tok})
        r = search(c, "John Smith")
        assert "Search leads" in r.text
        data = c.get("/cases/1/export.json").json()
        assert data["case"]["kind"] == "name"
        assert ["username", "jsmith"] in data["pivots"]
        assert data["corroborated_sites"] == {} and data["identifiers"] == {}


def test_only_web_links_are_clickable(settings):
    class Sneaky(Module):
        name, label, kinds = "sneaky", "Sneaky", ("username",)

        def run(self, query, settings):
            return ModuleResult(findings=[
                Finding(site="Bad", url="javascript:alert(1)", confidence="low",
                        data={"domain": "bad.example", "links": ["javascript:alert(2)"]}),
                Finding(site="Good", url="https://good.example/u", confidence="low", data={"domain": "good.example"}),
            ])

    app = create_app(settings, db=Database(":memory:"), modules=[Sneaky()], inline_jobs=True)
    with TestClient(app, base_url="https://testserver") as c:
        tok = csrf_from(c.get("/login").text)
        c.post("/login", data={"username": settings.username, "password": PASSWORD, "csrf": tok})
        tok = csrf_from(c.get("/").text)
        html = c.post("/search", data={"query": "someone", "kind": "username", "csrf": tok}).text
    assert 'href="https://good.example/u"' in html
    assert 'href="javascript' not in html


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
        tok = csrf_from(c.get("/login").text)
        c.post("/login", data={"username": settings.username, "password": PASSWORD, "csrf": tok})
        html = search(c, "pat@example.com").text
    assert 'data-obj="n0"' in html and "/static/edith.js" in html
    assert "pat99" in html and "Canva" in html and "Breaches by year" in html
    assert "Trace this username" in html
