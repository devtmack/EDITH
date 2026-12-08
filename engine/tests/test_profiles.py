import pytest

from edith_engine.model import Basis, Claim, Entity, Kind, Match, Predicate, SourceRef, Status
from edith_engine.profiles import build_profile, merge_entities, normalize_place
from edith_engine.store.sqlite import SqliteStore


@pytest.fixture
def store():
    s = SqliteStore(":memory:")
    yield s
    s.close()


def link(store, subject, predicate, target, *, basis, source, match=Match.EXACT, status=None, url=""):
    claim = Claim(
        subject_id=subject.id, predicate=predicate, object_id=target.id,
        basis=basis, match=match, source=SourceRef(id=source, url=url),
    )
    stored = store.put_claim(claim)
    if status is not None:
        store.set_status(stored.id, status)
    return stored


@pytest.fixture
def graph(store):
    email = store.put_entity(Entity(kind=Kind.EMAIL, value="a@b.co"))
    account = store.put_entity(Entity(kind=Kind.ACCOUNT, value="github.com:devtmack"))
    name = store.put_entity(Entity(kind=Kind.NAME, value="Tyler Mack"))
    org = store.put_entity(Entity(kind=Kind.ORGANIZATION, value="Mack Desk"))
    place = store.put_entity(Entity(kind=Kind.LOCATION, value="123 Main St, Richmond, VA 23220"))
    breach = store.put_entity(Entity(kind=Kind.BREACH, value="Adobe"))
    link(store, email, Predicate.HAS_ACCOUNT, account, basis=Basis.PLATFORM, source="github_email")
    link(store, account, Predicate.HAS_NAME, name, basis=Basis.SELF, source="github_username")
    link(store, account, Predicate.WORKS_AT, org, basis=Basis.SELF, source="github_username")
    link(store, account, Predicate.LOCATED_IN, place, basis=Basis.SELF, source="github_username")
    link(store, email, Predicate.APPEARED_IN_BREACH, breach, basis=Basis.THIRD_PARTY, source="xposedornot")
    return {"email": email, "account": account, "name": name, "org": org, "place": place, "breach": breach}


def test_profile_gathers_facts_across_the_component(store, graph):
    profile = build_profile(store, graph["email"].id)

    assert profile.names[0].value == "Tyler Mack"
    assert profile.names[0].score == pytest.approx(0.72)
    assert {i.value for i in profile.organizations} == {"Mack Desk"}
    assert {i.value for i in profile.breaches} == {"Adobe"}
    assert graph["account"].id in profile.component


def test_pin_never_invents_a_street(store, graph):
    profile = build_profile(store, graph["email"].id)
    assert profile.pin is not None
    assert profile.pin.value == "Richmond, VA"
    assert "Main St" not in profile.pin.value
    assert "23220" not in profile.pin.value


def test_weak_links_do_not_merge_strangers(store, graph):
    stranger = store.put_entity(Entity(kind=Kind.ACCOUNT, value="reddit.com:johndoe"))
    phone = store.put_entity(Entity(kind=Kind.PHONE, value="+16502530000"))
    weak = link(
        store, graph["account"], Predicate.SAME_AS, stranger,
        basis=Basis.INFERRED, source="guess", match=Match.NAME,
    )
    link(store, stranger, Predicate.HAS_PHONE, phone, basis=Basis.SELF, source="reddit_username")

    profile = build_profile(store, graph["email"].id)
    assert stranger.id not in profile.component
    assert profile.phones == [], "a name-strength link must not pull a stranger's phone in"

    # a human saying yes overrides the threshold
    store.set_status(weak.id, Status.YES)
    profile = build_profile(store, graph["email"].id)
    assert stranger.id in profile.component
    assert [p.value for p in profile.phones] == ["+16502530000"]


def test_a_rejected_fact_is_kept_but_not_used(store, graph):
    profile = build_profile(store, graph["email"].id)
    name_item = next(i for i in profile.names if i.entity_id == graph["name"].id)
    claim = store.claims_for(graph["account"].id)
    name_claim = next(c for c in claim if c.predicate is Predicate.HAS_NAME)
    store.set_status(name_claim.id, Status.NO)

    profile = build_profile(store, graph["email"].id)
    item = next(i for i in profile.names if i.entity_id == graph["name"].id)
    assert item.status == "no"
    assert item.score == 0.0
    assert profile.card()["name"] is None, "a rejected name cannot be the card's name"


def test_a_confirmed_place_beats_an_unconfirmed_one(store, graph):
    other = store.put_entity(Entity(kind=Kind.LOCATION, value="Harrisonburg, VA"))
    claim = link(
        store, graph["account"], Predicate.LOCATED_IN, other,
        basis=Basis.SELF, source="website",
    )
    store.set_status(claim.id, Status.YES)
    profile = build_profile(store, graph["email"].id)
    assert profile.pin.value == "Harrisonburg, VA"


def test_card_reports_what_it_knows(store, graph):
    card = build_profile(store, graph["email"].id).card()
    assert card["name"].value == "Tyler Mack"
    assert card["employer"].value == "Mack Desk"
    assert card["location"].value == "Richmond, VA"
    assert card["picture"] is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("123 Main St, Richmond, VA 23220", "Richmond, VA"),
        ("Richmond, Virginia, USA", "Richmond, Virginia"),
        ("Harrisonburg, VA 22801, United States", "Harrisonburg, VA"),
        ("Mountain View, CA", "Mountain View, CA"),
        ("Berlin, Germany", "Berlin, Germany"),
        ("", ""),
    ],
)
def test_normalize_place(raw, expected):
    assert normalize_place(raw) == expected


def test_merge_unifies_two_identifiers_only_when_a_human_says_so(store, graph):
    other = store.put_entity(Entity(kind=Kind.ACCOUNT, value="reddit.com:devtmack"))
    phone = store.put_entity(Entity(kind=Kind.PHONE, value="+16502530000"))
    link(store, other, Predicate.HAS_PHONE, phone, basis=Basis.SELF, source="reddit_username")

    before = build_profile(store, graph["email"].id)
    assert before.phones == [], "the two accounts are not connected yet"

    person = merge_entities(store, [graph["email"].id, other.id], label="Tyler Mack")
    assert person.kind is Kind.PERSON

    after = build_profile(store, person.id)
    assert other.id in after.component
    assert [p.value for p in after.phones] == ["+16502530000"]
    assert after.names[0].value == "Tyler Mack"


def test_merge_is_idempotent_and_reuses_the_person(store, graph):
    first = merge_entities(store, [graph["email"].id, graph["account"].id], label="Tyler")
    again = merge_entities(store, [graph["email"].id, graph["account"].id])
    assert first.id == again.id

    third = store.put_entity(Entity(kind=Kind.PHONE, value="+16502530000"))
    extended = merge_entities(store, [graph["email"].id, third.id])
    assert extended.id == first.id, "merging a new identifier joins the existing person"


def test_merge_refuses_nonsense(store, graph):
    with pytest.raises(ValueError):
        merge_entities(store, [graph["email"].id])
    with pytest.raises(ValueError):
        merge_entities(store, [graph["email"].id, "does-not-exist"])


def test_a_shared_handle_is_a_candidate_not_an_identity(store):
    """C1: the same handle on two sites does not make one person."""
    seed = store.put_entity(Entity(kind=Kind.USERNAME, value="john"))
    github = store.put_entity(Entity(kind=Kind.ACCOUNT, value="github.com:john"))
    reddit = store.put_entity(Entity(kind=Kind.ACCOUNT, value="reddit.com:john"))
    name = store.put_entity(Entity(kind=Kind.NAME, value="John Smith"))

    gh_link = link(store, seed, Predicate.HAS_ACCOUNT, github,
                   basis=Basis.PLATFORM, source="github_username", match=Match.HANDLE)
    link(store, seed, Predicate.HAS_ACCOUNT, reddit,
         basis=Basis.PLATFORM, source="reddit_username", match=Match.HANDLE)
    link(store, github, Predicate.HAS_NAME, name, basis=Basis.SELF, source="github_username")

    profile = build_profile(store, seed.id)
    assert {a.value for a in profile.accounts} == {"github.com:john", "reddit.com:john"}
    assert profile.names == [], "a handle match must not attribute an account's name to the person"

    store.set_status(gh_link.id, Status.YES)
    profile = build_profile(store, seed.id)
    assert [n.value for n in profile.names] == ["John Smith"], "a human yes promotes the candidate"


def test_profile_items_say_what_kind_of_evidence_they_rest_on(store, graph):
    profile = build_profile(store, graph["email"].id)
    assert profile.names[0].basis == "self_published"
    assert profile.as_dict()["names"][0]["basis"] == "self_published"
