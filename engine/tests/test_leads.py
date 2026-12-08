import pytest

from edith_engine.leads import username_candidates


def test_candidates_are_ordered_and_deduped():
    out = username_candidates("John Doe")
    assert out[0] == "johndoe"
    assert "john.doe" in out and "jdoe" in out
    assert len(out) == len(set(out))


def test_single_name_gives_one_candidate():
    assert username_candidates("Cher") == ["cher"]


def test_punctuation_and_extra_spaces_do_not_matter():
    assert username_candidates("  John   Q. Doe ")[0] == "johndoe"


def test_empty_name_gives_nothing():
    assert username_candidates("   ") == []


def test_limit_is_respected():
    assert len(username_candidates("John Doe", limit=3)) == 3
