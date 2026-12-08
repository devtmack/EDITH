"""Person* types: nodeKey is a stable key the graph merges on; nodeLabel is the
human form the canvas draws. A label that changed with the name must not fork the
node, so only the key decides identity."""

from flowsint_types import (
    PersonAccount,
    PersonBreach,
    PersonEmail,
    PersonLocation,
    PersonOrganization,
    PersonPerson,
    PersonPhone,
    SocialAccount,
    get_type,
)


def test_upstream_social_account_labels_from_the_display_name():
    # Why PersonAccount overrides compute_label: upstream's label changes with the name.
    s = SocialAccount(
        username="devtmack", platform="github.com", display_name="Tyler Mack"
    )
    assert s.nodeLabel == "Tyler Mack (@devtmack)"


def test_account_key_is_platform_and_handle_label_is_the_name():
    a = PersonAccount(
        platform="GitHub.com", username="torvalds", display_name="Linus Torvalds"
    )
    assert a.nodeKey == "github.com:torvalds"
    assert a.nodeLabel == "Linus Torvalds"
    assert a.display_name == "Linus Torvalds"
    renamed = PersonAccount(
        platform="github.com", username="torvalds", display_name="Someone Else"
    )
    assert renamed.nodeKey == a.nodeKey
    assert (
        PersonAccount(platform="github.com", username="torvalds").nodeLabel
        == "torvalds"
    )


def test_account_without_handle_or_platform_still_has_a_key():
    assert PersonAccount(platform="x.com").nodeKey.startswith("x.com:")
    assert PersonAccount(username="bob").nodeKey == "unknown:bob"


def test_keys_are_prefixed_and_labels_keep_display_casing():
    cases = [
        (PersonEmail(email=" A@B.co "), "email:a@b.co", "A@B.co"),
        (
            PersonPhone(number="+1 (415) 555-0100"),
            "phone:+14155550100",
            "+1 (415) 555-0100",
        ),
        (
            PersonPerson(person_id="name_9f", full_name="Ada L."),
            "person:name_9f",
            "Ada L.",
        ),
        (PersonPerson(person_id="name_9f"), "person:name_9f", "name_9f"),
        (PersonLocation(place="Portland,  OR"), "place:portland, or", "Portland,  OR"),
        (
            PersonOrganization(name="Linux Foundation"),
            "org:linux foundation",
            "Linux Foundation",
        ),
        (PersonBreach(name="Adobe 2013"), "breach:adobe 2013", "Adobe 2013"),
    ]
    for obj, key, label in cases:
        assert (obj.nodeKey, obj.nodeLabel) == (key, label)
    assert (
        PersonPerson(person_id="name_9f", full_name="Ada").nodeKey
        == PersonPerson(person_id="name_9f", full_name="Ada L.").nodeKey
    )


def test_provenance_fields_and_registry():
    a = PersonAccount(
        platform="gitlab.com",
        username="a",
        confidence=0.55,
        confidence_label="possible",
        review_state="maybe",
        source_module="gitlab_username",
        source_claim_ids=["c1", "c2"],
        primary_claim_id="c2",
    )
    assert a.review_state == "maybe" and a.source_claim_ids == ["c1", "c2"]
    assert a.primary_claim_id == "c2"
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
    assert dumped["nodeKey"] == "github.com:x"
