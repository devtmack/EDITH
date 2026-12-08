import pytest

from edith_engine.model import Basis, Match
from edith_engine.sources.maigret_scoring import Evidence, classify, judge


@pytest.mark.parametrize(
    ("evidence", "basis", "match", "weight"),
    [
        (Evidence.ACCOUNT_OBJECT, Basis.PLATFORM, Match.EXACT, 0.95),
        (Evidence.MESSAGE_BOTH, Basis.PLATFORM, Match.EXACT, 0.80),
        (Evidence.URL_PRESENCE, Basis.PLATFORM, Match.EXACT, 0.75),
        (Evidence.PAIRED_CONTROLS, Basis.PLATFORM, Match.EXACT, 0.60),
        (Evidence.MESSAGE_PRESENCE_ONLY, Basis.THIRD_PARTY, Match.HANDLE, 0.45),
        (Evidence.BARE_STATUS, Basis.THIRD_PARTY, Match.HANDLE, 0.20),
        (Evidence.ABSENCE_ONLY, Basis.THIRD_PARTY, Match.HANDLE, 0.15),
        (Evidence.SIMILAR, None, Match.HANDLE, 0.0),
        (Evidence.NONE, None, Match.HANDLE, 0.0),
        (Evidence.UNKNOWN, None, Match.HANDLE, 0.0),
    ],
)
def test_the_table_is_c1(evidence, basis, match, weight):
    verdict = judge(evidence)
    assert (verdict.basis, verdict.match, verdict.weight) == (basis, match, weight)


def test_only_first_party_evidence_earns_an_exact_match():
    exact = {e for e in Evidence if judge(e).match is Match.EXACT}
    assert exact == {
        Evidence.ACCOUNT_OBJECT, Evidence.MESSAGE_BOTH,
        Evidence.URL_PRESENCE, Evidence.PAIRED_CONTROLS,
    }


def test_a_bare_status_is_a_weak_hit_not_a_lead():
    verdict = judge(Evidence.BARE_STATUS)
    assert verdict.is_positive, "a 2xx is still a hit"
    assert verdict.weight < judge(Evidence.MESSAGE_PRESENCE_ONLY).weight


def test_blocked_and_rate_limited_are_never_evidence():
    assert classify("status_code", blocked=True) is Evidence.UNKNOWN
    assert classify("message", status=429) is Evidence.UNKNOWN
    assert classify("message", status=999) is Evidence.UNKNOWN
    assert judge(Evidence.UNKNOWN).is_positive is False


def test_similar_search_is_a_lead_not_a_hit():
    assert classify("message", is_similar=True) is Evidence.SIMILAR
    assert judge(Evidence.SIMILAR).is_positive is False


def test_message_checks_depend_on_which_markers_exist():
    assert classify("message", has_presence_markers=True, has_absence_markers=True) is Evidence.MESSAGE_BOTH
    assert classify("message", has_presence_markers=True, has_absence_markers=False) is Evidence.MESSAGE_PRESENCE_ONLY
    assert classify("message", has_presence_markers=False, has_absence_markers=True) is Evidence.ABSENCE_ONLY
    assert classify("message", has_presence_markers=False, has_absence_markers=False) is Evidence.NONE


def test_status_and_redirect_checks_need_controls_to_be_worth_anything():
    assert classify("status_code") is Evidence.BARE_STATUS
    assert classify("status_code", paired_controls=True) is Evidence.PAIRED_CONTROLS
    assert classify("response_url", has_presence_markers=False) is Evidence.BARE_STATUS
    assert classify("response_url", has_presence_markers=True) is Evidence.URL_PRESENCE


def test_an_account_object_wins_over_everything_else():
    assert classify("message", has_account_object=True, blocked=False) is Evidence.ACCOUNT_OBJECT
