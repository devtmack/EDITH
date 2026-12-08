import pytest

from edith_engine.model import Basis, Claim, Match, Predicate, SourceRef, Status, assess


def make(source_id, basis, status=Status.UNSET, reliability=1.0, target="account_1"):
    return Claim(
        subject_id="email_1",
        predicate=Predicate.HAS_ACCOUNT,
        object_id=target,
        basis=basis,
        source=SourceRef(id=source_id, reliability=reliability),
        status=status,
    )


def score(*claims):
    return assess(list(claims)).score


def test_no_claims_is_unknown():
    a = assess([])
    assert a.score == 0.0 and a.label == "unknown"


def test_single_inference_stays_weak():
    assert score(make("github", Basis.INFERRED)) == pytest.approx(0.4)


def test_independent_sources_combine_with_noisy_or():
    # 1 - (1-0.4)(1-0.4) = 0.64, under the 0.7 corroborated cap for inferences
    assert score(make("a", Basis.INFERRED), make("b", Basis.INFERRED)) == pytest.approx(0.64)


def test_repeating_one_source_is_not_corroboration():
    assert score(make("a", Basis.INFERRED), make("a", Basis.INFERRED)) == pytest.approx(0.4)


def test_platform_observation_is_strong_but_not_certain():
    assert score(make("gravatar", Basis.PLATFORM)) == pytest.approx(0.9)


def test_strong_plus_weak_is_capped_at_ceiling():
    assert score(make("gravatar", Basis.PLATFORM), make("maigret", Basis.THIRD_PARTY)) == pytest.approx(0.95)


def test_human_yes_is_absolute():
    a = assess([make("a", Basis.INFERRED, Status.YES)])
    assert a.score == 1.0 and a.confirmed and a.label == "confirmed"


def test_human_no_vetoes_everything():
    a = assess([make("a", Basis.PLATFORM, Status.NO)])
    assert a.score == 0.0 and a.rejected and a.label == "rejected"


def test_human_no_removes_only_that_claim():
    assert score(make("a", Basis.PLATFORM, Status.NO), make("b", Basis.THIRD_PARTY)) == pytest.approx(0.6)


def test_maybe_halves_the_weight():
    assert score(make("a", Basis.INFERRED, Status.MAYBE)) == pytest.approx(0.2)


def test_source_reliability_scales_the_weight():
    assert score(make("a", Basis.THIRD_PARTY, reliability=0.5)) == pytest.approx(0.3)


def test_labels_track_the_score():
    assert assess([make("a", Basis.PLATFORM)]).label == "likely"
    assert assess([make("a", Basis.THIRD_PARTY)]).label == "possible"
    assert assess([make("a", Basis.INFERRED)]).label == "weak"


def test_a_name_match_is_worth_far_less_than_an_exact_identifier():
    exact = Claim(
        subject_id="email_1", predicate=Predicate.HAS_ACCOUNT, object_id="account_1",
        basis=Basis.PLATFORM, source=SourceRef(id="a"),
    )
    by_name = Claim(
        subject_id="email_1", predicate=Predicate.HAS_ACCOUNT, object_id="account_1",
        basis=Basis.PLATFORM, match=Match.NAME, source=SourceRef(id="b"),
    )
    assert assess([exact]).score == pytest.approx(0.9)
    assert assess([by_name]).score == pytest.approx(0.27)  # 0.9 * 0.3
    assert assess([by_name]).label == "weak"


def test_match_strength_does_not_weaken_ordinary_facts():
    bio = Claim(
        subject_id="person_1", predicate=Predicate.HAS_BIO, value="hello",
        basis=Basis.SELF, match=Match.NAME, source=SourceRef(id="site"),
    )
    assert assess([bio]).score == pytest.approx(0.72)


def test_zero_weight_evidence_changes_nothing():
    """C5 #5: a source with reliability 0 must not raise the cap or count as a source."""
    base = [make(name, Basis.INFERRED) for name in ("a", "b", "c")]
    with_zero = base + [make("z", Basis.PLATFORM, reliability=0.0)]

    before, after = assess(base), assess(with_zero)
    assert before.score == pytest.approx(0.7)
    assert after.score == pytest.approx(0.7), "the ceiling must not move"
    assert after.basis is before.basis is Basis.INFERRED
    assert after.independent_sources == before.independent_sources == 3
