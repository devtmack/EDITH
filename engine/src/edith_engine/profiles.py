"""Turning the graph into an answer about one person.

Two jobs, deliberately separate:

1. **Gather** everything reachable from an anchor through *identity* edges, and only
   through edges strong enough to be trusted. This is the difference between a persons
   tool and a name-collision generator: a `name`-strength link (0.27) does not get to pull
   a stranger's phone numbers into someone's profile, however many times it appears.
2. **Resolve** that pool into a card: name, picture, place, employer, school — each with
   its score, its sources and a reason, or empty with a reason.

Nothing here guesses. An empty field says why it is empty.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from .model import Basis, Claim, Entity, Kind, Match, Predicate, SourceRef, Status, assess
from .model.confidence import WEIGHTS
from .store.base import Store

IDENTITY_PREDICATES = frozenset(
    {
        Predicate.SAME_AS, Predicate.HAS_ACCOUNT, Predicate.HAS_EMAIL,
        Predicate.HAS_PHONE, Predicate.REGISTERED_ON, Predicate.PUBLISHED_KEY,
        Predicate.HAS_AVATAR, Predicate.LINKED_FROM,
    }
)

BUCKETS: dict[Predicate, str] = {
    Predicate.HAS_NAME: "names",
    Predicate.HAS_ACCOUNT: "accounts",
    Predicate.HAS_EMAIL: "emails",
    Predicate.HAS_PHONE: "phones",
    Predicate.LOCATED_IN: "locations",
    Predicate.HAS_LOCATION: "locations",
    Predicate.WORKS_AT: "organizations",
    Predicate.STUDIES_AT: "schools",
    Predicate.APPEARED_IN_BREACH: "breaches",
    Predicate.HAS_AVATAR: "avatars",
}

_COUNTRIES = {"usa", "us", "united states", "united states of america", "uk", "united kingdom",
              "canada"}  # not "ca": that is California far more often than Canada


def normalize_place(value: str) -> str:
    """The smallest place the evidence defends: never a street, country dropped when known."""
    parts = [p.strip() for p in value.split(",") if p.strip()]
    cleaned: list[str] = []
    for part in parts:
        tokens = part.split()
        # A part that *starts* with a number is a street line ("123 Main St").
        if tokens and tokens[0].replace("-", "").isdigit():
            continue
        # Elsewhere a number is a unit or a postcode: keep the word, drop the digits.
        kept = [t for t in tokens if not any(ch.isdigit() for ch in t)]
        if not kept:
            continue
        joined = " ".join(kept)
        if joined.casefold() in _COUNTRIES:
            continue
        cleaned.append(joined)
    return ", ".join(cleaned[:2]) or value.strip()


@dataclass
class Item:
    value: str
    kind: str
    score: float
    label: str
    status: str
    basis: str = ""  # strongest kind of evidence behind it
    sources: list[str] = field(default_factory=list)
    evidence: int = 0
    entity_id: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "value": self.value, "kind": self.kind, "score": self.score,
            "label": self.label, "status": self.status, "basis": self.basis,
            "sources": self.sources,
            "evidence": self.evidence, "entity_id": self.entity_id,
        }


@dataclass
class Profile:
    anchor_id: str
    names: list[Item] = field(default_factory=list)
    accounts: list[Item] = field(default_factory=list)
    emails: list[Item] = field(default_factory=list)
    phones: list[Item] = field(default_factory=list)
    locations: list[Item] = field(default_factory=list)
    organizations: list[Item] = field(default_factory=list)
    schools: list[Item] = field(default_factory=list)
    breaches: list[Item] = field(default_factory=list)
    avatars: list[Item] = field(default_factory=list)
    pin: Item | None = None
    component: list[str] = field(default_factory=list)

    def _bucket(self, name: str) -> list[Item]:
        return getattr(self, name)

    def best(self, name: str, floor: float = 0.35) -> Item | None:
        """Highest-scoring item that a human has not rejected."""
        for item in self._bucket(name):
            if item.status != Status.NO.value and item.score >= floor:
                return item
        return None

    def card(self) -> dict[str, object]:
        return {
            "name": self.best("names"),
            "picture": self.best("avatars"),
            "location": self.pin,
            "employer": self.best("organizations"),
            "school": self.best("schools"),
            "accounts": len([a for a in self.accounts if a.status != Status.NO.value]),
            "breaches": len([b for b in self.breaches if b.status != Status.NO.value]),
        }

    def as_dict(self) -> dict[str, object]:
        return {
            "anchor_id": self.anchor_id,
            "component": self.component,
            "names": [i.as_dict() for i in self.names],
            "accounts": [i.as_dict() for i in self.accounts],
            "emails": [i.as_dict() for i in self.emails],
            "phones": [i.as_dict() for i in self.phones],
            "locations": [i.as_dict() for i in self.locations],
            "organizations": [i.as_dict() for i in self.organizations],
            "schools": [i.as_dict() for i in self.schools],
            "breaches": [i.as_dict() for i in self.breaches],
            "avatars": [i.as_dict() for i in self.avatars],
            "pin": self.pin.as_dict() if self.pin else None,
            "card": {k: (v.as_dict() if isinstance(v, Item) else v) for k, v in self.card().items()},
        }


def component_of(store: Store, anchor_id: str, *, min_link: float = 0.6) -> list[str]:
    """Everything connected to the anchor by a link strong enough to trust.

    A human `yes` overrides the threshold; a human `no` severs the link. That is what
    keeps a rejected connection from dragging its facts back in on the next build.
    """
    seen = [anchor_id]
    queue = [anchor_id]
    while queue:
        current = queue.pop()
        for claim in store.claims_for(current) + store.claims_about(current):
            if claim.predicate not in IDENTITY_PREDICATES:
                continue
            if claim.status is Status.NO:
                continue
            # A shared handle is not evidence of one person (C1). It is a candidate:
            # shown, expandable only once a human says these really are the same.
            if claim.match in (Match.HANDLE, Match.NAME) and claim.status is not Status.YES:
                continue
            score = store.assess(claim.subject_id, claim.predicate.value, claim.target).score
            if claim.status is not Status.YES and score < min_link:
                continue
            other = claim.object_id if claim.subject_id == current else claim.subject_id
            if other and other not in seen:
                seen.append(other)
                queue.append(other)
    return seen


def _status(claims: list[Claim]) -> str:
    marks = {c.status for c in claims}
    if Status.YES in marks:
        return Status.YES.value
    if Status.MAYBE in marks:
        return Status.MAYBE.value
    if marks == {Status.NO}:
        return Status.NO.value
    return Status.UNSET.value


def build_profile(store: Store, anchor_id: str, *, min_link: float = 0.6) -> Profile:
    component = component_of(store, anchor_id, min_link=min_link)
    profile = Profile(anchor_id=anchor_id, component=component)

    grouped: dict[tuple[str, str], list[Claim]] = {}
    for claim in store.all_claims():
        if claim.subject_id not in component or not claim.object_id:
            continue
        bucket = BUCKETS.get(claim.predicate)
        if bucket is None:
            continue
        grouped.setdefault((bucket, claim.object_id), []).append(claim)

    for (bucket, entity_id), claims in grouped.items():
        entity = store.get_entity(entity_id)
        if entity is None:
            continue
        assessment = assess(claims)
        item = Item(
            value=entity.display or entity.value,
            kind=entity.kind.value,
            score=assessment.score,
            label=assessment.label,
            status=_status(claims),
            basis=max(claims, key=lambda c: WEIGHTS[c.basis]).basis.value,
            sources=sorted({c.source.id for c in claims}),
            evidence=sum(c.observations for c in claims),
            entity_id=entity_id,
        )
        getattr(profile, bucket).append(item)

    for bucket in ("names", "accounts", "emails", "phones", "locations",
                   "organizations", "schools", "breaches", "avatars"):
        getattr(profile, bucket).sort(key=lambda i: (-i.score, -i.evidence, i.value.lower()))

    profile.pin = _resolve_pin(profile.locations)
    return profile


def _resolve_pin(locations: list[Item]) -> Item | None:
    """Prefer a confirmed place, then the best-supported one, normalised to city level."""
    live = [i for i in locations if i.status != Status.NO.value and i.score >= 0.3]
    if not live:
        return None
    live.sort(key=lambda i: (i.status != Status.YES.value, -i.score, -i.evidence))
    chosen = live[0]
    return Item(
        value=normalize_place(chosen.value), kind=chosen.kind, score=chosen.score,
        label=chosen.label, status=chosen.status, basis=chosen.basis,
        sources=list(chosen.sources),
        evidence=chosen.evidence, entity_id=chosen.entity_id,
    )


def _existing_person(store: Store, member_ids: list[str]) -> Entity | None:
    """If a member already belongs to a confirmed person, merge into that one."""
    for member_id in member_ids:
        for claim in store.claims_for(member_id):
            if claim.predicate is not Predicate.SAME_AS or not claim.object_id:
                continue
            other = store.get_entity(claim.object_id)
            if other and other.kind is Kind.PERSON and claim.status is Status.YES:
                return other
    return None


def merge_entities(store: Store, entity_ids: list[str], label: str = "") -> Entity:
    """Collapse identifiers into one person, because a human said so.

    This is the only way two things become one node. The link is recorded as a
    `human_confirmed` SAME_AS claim, so it is evidence like everything else: it can be
    seen, scored, and later reversed by flipping the mark to `no`.
    """
    members: list[Entity] = []
    for entity_id in entity_ids:
        entity = store.get_entity(entity_id)
        if entity is None:
            raise ValueError(f"unknown entity {entity_id}")
        members.append(entity)

    unique = {m.id for m in members}
    if len(unique) < 2:
        raise ValueError("a merge needs at least two distinct entities")
    if any(m.kind is Kind.PERSON for m in members):
        raise ValueError("cannot merge a person into a merge; use the existing person")

    person = _existing_person(store, list(unique))
    if person is None:
        person = store.put_entity(
            Entity(kind=Kind.PERSON, value=f"person:{uuid.uuid4().hex[:12]}", display=label or "person")
        )

    for member in members:
        store.put_claim(
            Claim(
                subject_id=member.id,
                predicate=Predicate.SAME_AS,
                object_id=person.id,
                basis=Basis.HUMAN,
                source=SourceRef(id="analyst", method="human"),
                status=Status.YES,
                raw=f"merged by the analyst into {person.display or person.value}",
            )
        )
    return person
