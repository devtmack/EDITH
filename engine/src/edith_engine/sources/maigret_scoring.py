"""C1's confidence taxonomy, as code.

`docs/research/C1-maigret-confidence.md` says how much a Maigret result is worth, by how
the hit was detected. That research is only useful if the adapter cannot quietly ignore
it, so it lives here as a pure function with the table pinned by tests.

Two things this enforces:

* a **shared handle is not an identity** (`Match.HANDLE`, never `EXACT`);
* a **bare 2xx is a lead** (weight 0.20), not a finding — the failure mode that makes
  status-code scanners useless without saying so.

`weight` is passed straight to the engine as the claim's `reliability`, so the engine's own
basis weights and caps still apply. The ordering is C1's, not reinvented here.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from ..model import Basis, Match


class Evidence(StrEnum):
    ACCOUNT_OBJECT = "account_object"
    MESSAGE_BOTH = "message_presence_and_absence"
    URL_PRESENCE = "url_presence_marker"
    PAIRED_CONTROLS = "paired_controls"
    MESSAGE_PRESENCE_ONLY = "message_presence_only"
    BARE_STATUS = "bare_status"
    ABSENCE_ONLY = "absence_only"
    SIMILAR = "similar_search"
    NONE = "none"
    UNKNOWN = "blocked_or_unknown"


@dataclass(frozen=True)
class Verdict:
    basis: Basis | None
    match: Match
    weight: float  # pass as the claim's `reliability`
    evidence: Evidence
    reason: str

    @property
    def is_positive(self) -> bool:
        return self.basis is not None and self.weight > 0


_TABLE: dict[Evidence, tuple[Basis | None, Match, float, str]] = {
    Evidence.ACCOUNT_OBJECT: (
        Basis.PLATFORM, Match.EXACT, 0.95,
        "first-party account object with the exact handle",
    ),
    Evidence.MESSAGE_BOTH: (
        Basis.PLATFORM, Match.EXACT, 0.80,
        "profile marker present and the site's missing-user marker absent",
    ),
    Evidence.URL_PRESENCE: (
        Basis.PLATFORM, Match.EXACT, 0.75,
        "2xx with an account-specific presence marker",
    ),
    Evidence.PAIRED_CONTROLS: (
        Basis.PLATFORM, Match.EXACT, 0.60,
        "endpoint answers differently for a known-present and a known-absent fixture",
    ),
    Evidence.MESSAGE_PRESENCE_ONLY: (
        Basis.THIRD_PARTY, Match.HANDLE, 0.45,
        "profile template seen, but no missing-user check",
    ),
    Evidence.BARE_STATUS: (
        Basis.THIRD_PARTY, Match.HANDLE, 0.20,
        "bare 2xx or redirect with nothing confirming the account",
    ),
    Evidence.ABSENCE_ONLY: (
        Basis.THIRD_PARTY, Match.HANDLE, 0.15,
        "only the absence list failed to match",
    ),
    Evidence.SIMILAR: (
        None, Match.HANDLE, 0.0,
        "similar-search result: a lead, not the exact account",
    ),
    Evidence.NONE: (None, Match.HANDLE, 0.0, "no usable evidence"),
    Evidence.UNKNOWN: (None, Match.HANDLE, 0.0, "blocked, rate-limited or unknown"),
}


def judge(evidence: Evidence) -> Verdict:
    basis, match, weight, reason = _TABLE[Evidence(evidence)]
    return Verdict(basis=basis, match=match, weight=weight, evidence=Evidence(evidence), reason=reason)


def classify(
    check_type: str,
    *,
    has_account_object: bool = False,
    has_presence_markers: bool = True,
    has_absence_markers: bool = True,
    paired_controls: bool = False,
    is_similar: bool = False,
    blocked: bool = False,
    status: int = 200,
) -> Evidence:
    """Map a Maigret check's configuration to the evidence it actually provides."""
    if blocked or status in (401, 403, 429, 999):
        return Evidence.UNKNOWN
    if is_similar:
        return Evidence.SIMILAR
    if has_account_object:
        return Evidence.ACCOUNT_OBJECT
    if paired_controls:
        return Evidence.PAIRED_CONTROLS
    if check_type == "message":
        if has_presence_markers and has_absence_markers:
            return Evidence.MESSAGE_BOTH
        if has_presence_markers:
            return Evidence.MESSAGE_PRESENCE_ONLY
        if has_absence_markers:
            return Evidence.ABSENCE_ONLY
        return Evidence.NONE
    if check_type == "response_url":
        return Evidence.URL_PRESENCE if has_presence_markers else Evidence.BARE_STATUS
    if check_type == "status_code":
        return Evidence.BARE_STATUS
    return Evidence.NONE
