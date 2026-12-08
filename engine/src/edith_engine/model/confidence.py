"""How much to believe a set of claims that all assert the same thing.

Two failure modes to avoid, in opposite directions:

* adding up claims from one source and calling it corroboration (three fields
  of the same Gravatar profile are one source, not three), and
* letting a single weak inference present itself as fact.

So: claims are grouped by *source id* first (independence), combined with a
noisy-OR (any independent source can raise belief, and the result saturates),
then capped by the strongest kind of evidence present. A human `yes` is
absolute; a human `no` removes a claim from the pool entirely.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .claim import Basis, Claim, Match, Predicate, Status

# Base belief for one claim of a given basis, before per-source reliability.
WEIGHTS: dict[Basis, float] = {
    Basis.HUMAN: 1.00,
    Basis.PLATFORM: 0.90,
    Basis.SELF: 0.72,
    Basis.THIRD_PARTY: 0.60,
    Basis.INFERRED: 0.40,
}

# No combination of that basis alone may exceed this.
CAPS: dict[Basis, float] = {
    Basis.HUMAN: 1.00,
    Basis.PLATFORM: 0.90,
    Basis.SELF: 0.85,
    Basis.THIRD_PARTY: 0.75,
    Basis.INFERRED: 0.60,
}

# How much a link is worth depends on how it was made. Applied only to predicates
# that assert identity, never to facts (a bio is a bio however you learned it).
MATCH_WEIGHTS: dict[Match, float] = {
    Match.EXACT: 1.00,
    Match.HANDLE: 0.70,
    Match.NAME_PLACE: 0.45,
    Match.NAME: 0.30,
}

IDENTITY_PREDICATES = frozenset(
    {
        Predicate.SAME_AS, Predicate.HAS_ACCOUNT, Predicate.HAS_EMAIL,
        Predicate.HAS_PHONE, Predicate.REGISTERED_ON, Predicate.PUBLISHED_KEY,
        Predicate.HAS_AVATAR, Predicate.LINKED_FROM,
    }
)

# "maybe" means the human is not sure, so the claim still counts, quietly.
MAYBE_FACTOR = 0.5

# Two or more independent sources raise the ceiling, but never to certainty.
CORROBORATION_BONUS = 0.10
CORROBORATED_CEILING = 0.95


@dataclass(frozen=True)
class Assessment:
    score: float
    independent_sources: int
    basis: Basis | None
    confirmed: bool
    rejected: bool

    @property
    def label(self) -> str:
        if self.confirmed:
            return "confirmed"
        if self.rejected:
            return "rejected"
        if self.score >= 0.85:
            return "likely"
        if self.score >= 0.6:
            return "possible"
        if self.score > 0:
            return "weak"
        return "unknown"


def assess(claims: Sequence[Claim]) -> Assessment:
    """Collapse the claims about one (subject, predicate, target) into a score."""
    if not claims:
        return Assessment(0.0, 0, None, False, False)

    live = [c for c in claims if c.status is not Status.NO]
    if any(c.status is Status.YES for c in claims):
        return Assessment(1.0, len({c.source.id for c in live}), Basis.HUMAN, True, False)
    if not live:
        return Assessment(0.0, 0, None, False, True)

    # One contribution per source: repeating yourself is not corroboration.
    # A zero contribution is not evidence: it must not raise the ceiling, change the
    # basis, or count towards corroboration (C5 finding 5).
    per_source: dict[str, tuple[float, Basis]] = {}
    for c in live:
        weight = WEIGHTS[c.basis] * c.source.reliability
        if c.predicate in IDENTITY_PREDICATES:
            weight *= MATCH_WEIGHTS[c.match]
        if c.status is Status.MAYBE:
            weight *= MAYBE_FACTOR
        if weight <= 0:
            continue
        previous = per_source.get(c.source.id)
        if previous is None or weight > previous[0]:
            per_source[c.source.id] = (weight, c.basis)

    if not per_source:
        return Assessment(0.0, 0, None, False, True)

    belief = 1.0
    for weight, _basis in per_source.values():
        belief *= 1.0 - weight
    belief = 1.0 - belief

    basis = max((b for _w, b in per_source.values()), key=lambda b: CAPS[b])
    cap = CAPS[basis]
    if len(per_source) >= 2:
        cap = min(CORROBORATED_CEILING, cap + CORROBORATION_BONUS)

    return Assessment(round(min(belief, cap), 3), len(per_source), basis, False, False)
