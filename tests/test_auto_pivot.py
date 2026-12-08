"""An email or phone search searches the usernames it found, as cases of their own."""

from __future__ import annotations

from edith.config import Settings
from edith.db import Database
from edith.jobs import JobRunner
from edith.modules import Finding, Module, ModuleResult


class AccountsByEmail(Module):
    name, label, kinds = "fake_email", "Accounts by email", ("email", "phone")

    def run(self, query, settings):
        return ModuleResult(findings=[
            Finding(site="GitHub: devtmack", confidence="high", data={"usernames": ["devtmack"]}),
            Finding(site="Old profile", confidence="medium", data={"usernames": ["bmack"]}),
            Finding(site="Lead", confidence="low", data={"lead": True, "usernames": ["not-a-hit"]}),
            Finding(site="Rubbish", confidence="high", data={"usernames": ["two words", ""]}),
        ])


class SecondEmailModule(Module):
    name, label, kinds = "fake_email2", "Another email module", ("email",)

    def run(self, query, settings):
        return ModuleResult(findings=[Finding(site="Site", confidence="medium", data={})])


class UsernameSweep(Module):
    name, label, kinds = "fake_sweep", "Username sweep", ("username",)

    def __init__(self, ran: list[str]):
        self.ran = ran

    def run(self, query, settings):
        self.ran.append(query)
        return ModuleResult(findings=[Finding(site="Site", confidence="high", data={"usernames": [query]})])


def runner(db: Database, modules: list[Module], **settings) -> JobRunner:
    base = {"auto_pivot": True, "auto_pivot_max": 3}
    return JobRunner(db, Settings(**{**base, **settings}), modules, inline=True)


def username_children(db: Database, case_id: int) -> list[str]:
    return [c["query"] for c in db.child_cases(case_id) if c["kind"] == "username"]


def test_found_usernames_get_their_own_case():
    db = Database(":memory:")
    ran: list[str] = []
    r = runner(db, [AccountsByEmail(), UsernameSweep(ran)])
    case = db.create_case("email", "jane@example.com")
    r.submit_case(case, "email", "jane@example.com")

    # best confidence first; the lead's username and the malformed one are not accounts
    assert username_children(db, case) == ["devtmack", "bmack"]
    assert ran == ["devtmack", "bmack"]


def test_the_case_being_searched_is_never_searched_again():
    db = Database(":memory:")
    ran: list[str] = []
    r = runner(db, [AccountsByEmail(), UsernameSweep(ran)])
    case = db.create_case("username", "devtmack")  # already searched
    email = db.create_case("email", "jane@example.com")
    r.submit_case(email, "email", "jane@example.com")

    assert "devtmack" not in username_children(db, email)
    assert "devtmack" not in ran


def test_the_limit_caps_how_many_cases_one_search_can_make():
    db = Database(":memory:")
    ran: list[str] = []
    r = runner(db, [AccountsByEmail(), UsernameSweep(ran)], auto_pivot_max=1)
    case = db.create_case("email", "jane@example.com")
    r.submit_case(case, "email", "jane@example.com")

    assert username_children(db, case) == ["devtmack"]


def test_pivot_can_be_turned_off():
    db = Database(":memory:")
    ran: list[str] = []
    r = runner(db, [AccountsByEmail(), UsernameSweep(ran)], auto_pivot=False)
    case = db.create_case("email", "jane@example.com")
    r.submit_case(case, "email", "jane@example.com")

    assert username_children(db, case) == []
    assert ran == []


def test_a_username_case_does_not_pivot_again():
    db = Database(":memory:")
    ran: list[str] = []
    r = runner(db, [AccountsByEmail(), UsernameSweep(ran)])
    case = db.create_case("username", "jane")
    r.submit_case(case, "username", "jane")

    assert db.child_cases(case) == []


def test_it_waits_until_every_module_of_the_case_has_finished():
    db = Database(":memory:")
    ran: list[str] = []
    r = runner(db, [AccountsByEmail(), SecondEmailModule(), UsernameSweep(ran)])
    case = db.create_case("email", "jane@example.com")
    r.submit_case(case, "email", "jane@example.com")

    # The pivot ran once, after the last module, not per module.
    assert username_children(db, case) == ["devtmack", "bmack"]
    assert ran == ["devtmack", "bmack"]


def test_phone_searches_pivot_too():
    db = Database(":memory:")
    ran: list[str] = []
    r = runner(db, [AccountsByEmail(), UsernameSweep(ran)])
    case = db.create_case("phone", "+17575550100")
    r.submit_case(case, "phone", "+17575550100")

    assert username_children(db, case) == ["devtmack", "bmack"]
