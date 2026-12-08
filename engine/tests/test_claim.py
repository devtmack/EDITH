import pytest

from edith_engine.model import Basis, Claim, Predicate, SourceRef, Status

SOURCE = SourceRef(id="gravatar", url="https://gravatar.com/x")


def claim(**over):
    base = dict(
        subject_id="email_1",
        predicate=Predicate.HAS_ACCOUNT,
        object_id="account_1",
        basis=Basis.PLATFORM,
        source=SOURCE,
    )
    base.update(over)
    return Claim(**base)


def test_id_is_stable_and_content_addressed():
    assert claim().id == claim().id
    assert claim().id.startswith("clm_")


def test_one_claim_per_source_and_target():
    same = claim()
    other_source = claim(source=SourceRef(id="maigret"))
    assert same.id == claim().id
    assert same.id != other_source.id, "a second source is a separate claim to corroborate"

    other_target = claim(object_id="account_2")
    assert same.id != other_target.id


def test_exactly_one_target_is_enforced():
    with pytest.raises(ValueError):
        claim(value="also", object_id="account_1")
    with pytest.raises(ValueError):
        claim(object_id=None, value=None)


def test_entity_predicates_reject_literals():
    with pytest.raises(ValueError):
        Claim(
            subject_id="email_1",
            predicate=Predicate.HAS_ACCOUNT,
            value="github.com:x",
            basis=Basis.PLATFORM,
            source=SOURCE,
        )


def test_literal_predicates_are_allowed():
    c = Claim(
        subject_id="person_1",
        predicate=Predicate.HAS_BIO,
        value="hello",
        basis=Basis.SELF,
        source=SOURCE,
    )
    assert c.target == "hello"
    assert c.value == "hello"


def test_corroborate_folds_repeat_observations():
    a, b = claim(), claim()
    b.observations = 3
    b.raw = "a longer snippet"
    a.corroborate(b)
    assert a.observations == 4
    assert a.raw == "a longer snippet"


def test_human_status_is_carried():
    assert claim().status is Status.UNSET
    assert claim(status=Status.MAYBE).status is Status.MAYBE
