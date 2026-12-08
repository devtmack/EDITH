import pytest

from edith_engine.model import Basis, Claim, Entity, Kind, Predicate, SourceRef, Status
from edith_engine.store.sqlite import SqliteStore


@pytest.fixture
def store():
    s = SqliteStore(":memory:")
    yield s
    s.close()


def test_entity_roundtrip(store):
    e = Entity(kind=Kind.EMAIL, value="Foo@Bar.com")
    store.put_entity(e)
    got = store.get_entity(e.id)
    assert got is not None
    assert got.value == "foo@bar.com"
    assert got.kind is Kind.EMAIL


def test_entity_upsert_keeps_richer_display(store):
    store.put_entity(Entity(kind=Kind.USERNAME, value="devtmack"))
    store.put_entity(Entity(kind=Kind.USERNAME, value="DevtMack", attrs={"site": "github"}))
    entities = store.entities_of_kind(Kind.USERNAME)
    assert len(entities) == 1
    assert entities[0].value == "devtmack"
    assert entities[0].attrs["site"] == "github"


def test_repeat_claim_folds_instead_of_duplicating(store):
    e = Entity(kind=Kind.EMAIL, value="a@b.co")
    target = Entity(kind=Kind.USERNAME, value="devtmack")
    c = Claim(
        subject_id=e.id, predicate=Predicate.HAS_ACCOUNT, object_id=target.id,
        basis=Basis.PLATFORM, source=SourceRef(id="gravatar"),
    )
    store.put_claim(c)
    store.put_claim(c)
    claims = store.claims_for(e.id)
    assert len(claims) == 1
    assert claims[0].observations == 2


def test_reingest_never_resurrects_a_rejection(store):
    e = Entity(kind=Kind.EMAIL, value="a@b.co")
    target = Entity(kind=Kind.ACCOUNT, value="github.com:devtmack")
    c = Claim(
        subject_id=e.id, predicate=Predicate.HAS_ACCOUNT, object_id=target.id,
        basis=Basis.PLATFORM, source=SourceRef(id="github"),
    )
    stored = store.put_claim(c)
    store.set_status(stored.id, Status.NO)

    store.put_claim(c)  # a later run finds it again
    assert store.get_claim(stored.id).status is Status.NO


def test_assess_uses_all_claims_for_a_triple(store):
    e = Entity(kind=Kind.EMAIL, value="a@b.co")
    target = Entity(kind=Kind.ACCOUNT, value="github.com:devtmack")
    for source in ("github", "maigret"):
        store.put_claim(
            Claim(
                subject_id=e.id, predicate=Predicate.HAS_ACCOUNT, object_id=target.id,
                basis=Basis.THIRD_PARTY, source=SourceRef(id=source),
            )
        )
    result = store.assess(e.id, Predicate.HAS_ACCOUNT.value, target.id)
    assert result.independent_sources == 2
    assert result.score == pytest.approx(0.84)


def test_run_audit_log(store):
    seed = store.put_entity(Entity(kind=Kind.EMAIL, value="a@b.co"))
    store.start_run("r1", seed.id, {"max_depth": 2})
    store.step("r1", 1, seed.id, 0, "demo", 3, 1)
    store.finish_run("r1", "complete", "", {"ok": True})
    run = store.get_run("r1")
    assert run["status"] == "complete"
    assert run["report"] == {"ok": True}


def test_deleting_an_entity_removes_its_claims_in_both_directions(store):
    seed = store.put_entity(Entity(kind=Kind.EMAIL, value="a@b.co"))
    account = store.put_entity(Entity(kind=Kind.ACCOUNT, value="github.com:devtmack"))
    name = Entity(kind=Kind.NAME, value="Tyler Mack")
    store.put_entity(name)
    store.put_claim(Claim(subject_id=seed.id, predicate=Predicate.HAS_ACCOUNT,
                          object_id=account.id, basis=Basis.PLATFORM, source=SourceRef(id="github")))
    store.put_claim(Claim(subject_id=account.id, predicate=Predicate.HAS_NAME,
                          object_id=name.id, basis=Basis.SELF, source=SourceRef(id="github")))

    removed = store.delete_entity(account.id)

    assert removed == {"entities": 1, "claims": 2}
    assert store.get_entity(account.id) is None
    assert store.claims_for(seed.id) == []
    assert store.get_entity(seed.id) is not None, "the seed survives"
    assert store.get_entity(name.id) is not None


def test_source_reliability_survives_the_round_trip(store):
    """It was silently lost, so every claim read back with reliability 1.0."""
    e = Entity(kind=Kind.EMAIL, value="a@b.co")
    target = Entity(kind=Kind.ACCOUNT, value="github.com:devtmack")
    claim = Claim(
        subject_id=e.id, predicate=Predicate.HAS_ACCOUNT, object_id=target.id,
        basis=Basis.PLATFORM, source=SourceRef(id="maigret", reliability=0.8),
    )
    store.put_claim(claim)

    stored = store.get_claim(claim.id)
    assert stored.source.reliability == pytest.approx(0.8)
    assert store.assess(e.id, Predicate.HAS_ACCOUNT.value, target.id).score == pytest.approx(0.72)
