"""Person* types: nodeLabel is a stable key, never a display name (Flowsint merges
nodes on nodeLabel, so a label that changed with the name would fork the node)."""

from flowsint_types import (
    PersonAccount,
    PersonBreach,
    PersonEmail,
    PersonLocation,
    PersonOrganization,
    PersonPerson,
    PersonPhone,
    get_type,
)


def test_account_label_is_platform_and_handle_not_the_name():
    a = PersonAccount(
        platform="GitHub.com", username="torvalds", display_name="Linus Torvalds"
    )
    assert a.nodeLabel == "github.com:torvalds"
    assert a.display_name == "Linus Torvalds"
    renamed = PersonAccount(
        platform="github.com", username="torvalds", display_name="Someone Else"
    )
    assert renamed.nodeLabel == a.nodeLabel


def test_account_without_handle_or_platform_still_has_a_key():
    assert PersonAccount(platform="x.com").nodeLabel.startswith("x.com:")
    assert PersonAccount(username="bob").nodeLabel == "unknown:bob"


def test_labels_are_prefixed_keys():
    assert PersonEmail(email=" A@B.co ").nodeLabel == "email:a@b.co"
    assert PersonPhone(number="+1 (415) 555-0100").nodeLabel == "phone:+14155550100"
    assert (
        PersonPerson(person_id="name_9f", full_name="Ada").nodeLabel == "person:name_9f"
    )
    assert (
        PersonPerson(person_id="name_9f", full_name="Ada L.").nodeLabel
        == "person:name_9f"
    )
    assert PersonLocation(place="Richmond,  VA").nodeLabel == "place:richmond, va"
    assert PersonOrganization(name="Acme Inc").nodeLabel == "org:acme inc"
    assert PersonBreach(name="Adobe").nodeLabel == "breach:adobe"


def test_provenance_fields_and_registry():
    a = PersonAccount(
        platform="gitlab.com",
        username="a",
        confidence=0.55,
        confidence_label="possible",
        review_state="maybe",
        source_module="gitlab_username",
        source_claim_ids=["c1"],
    )
    assert a.review_state == "maybe" and a.source_claim_ids == ["c1"]
    for name in (
        "PersonAccount",
        "PersonEmail",
        "PersonPhone",
        "PersonPerson",
        "PersonLocation",
        "PersonOrganization",
        "PersonBreach",
    ):
        assert get_type(name) is not None
        assert (
            get_type(name).detect("anything") is False
        )  # never guessed from pasted text


def test_unset_fields_stay_unset_so_rewrites_dont_clear_marks():
    a = PersonAccount(platform="github.com", username="x", confidence=0.9)
    dumped = a.model_dump(exclude_unset=True)
    assert "review_state" not in dumped
