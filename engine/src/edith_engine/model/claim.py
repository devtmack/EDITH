"""Claims: the unit of evidence.

The graph is a *view* of claims, not the other way round. One observation from
one source is a claim; several claims that agree become a corroborated fact;
a human decision becomes the strongest claim of all and can also veto.

This is the difference between an OSINT tool and a screenshot folder: every
edge carries who said it, when, from where, how much it should be believed, and
whether a human has ruled on it.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Basis(StrEnum):
    """Why we believe a claim, which is not the same as who sent it."""

    HUMAN = "human_confirmed"  # an analyst clicked yes
    PLATFORM = "platform_observed"  # the platform itself asserts it (verified email, Gravatar profile)
    SELF = "self_published"  # the subject said it about themselves (bio, own site)
    THIRD_PARTY = "third_party_index"  # a third party asserts it (breach catalog, search index)
    INFERRED = "inferred"  # we worked it out (commit email, handle pattern)


class Match(StrEnum):
    """How two things were tied together — the strongest accuracy lever there is.

    A source can be perfectly reliable and still only prove a name matches, which
    is a different claim from "this exact email owns this exact account".
    """

    EXACT = "exact"  # same email / E.164 / PGP fingerprint / avatar hash
    HANDLE = "handle"  # same handle, or a link the subject published
    NAME_PLACE = "name_place"  # same name and same city
    NAME = "name"  # same name, nothing else


class Status(StrEnum):
    UNSET = "unset"
    YES = "yes"
    NO = "no"
    MAYBE = "maybe"


class Predicate(StrEnum):
    """Edge vocabulary. UPPER_SNAKE verbs, one direction, read left to right."""

    SAME_AS = "same_as"  # this identifier and that one are one human
    HAS_NAME = "has_name"
    HAS_EMAIL = "has_email"
    HAS_PHONE = "has_phone"
    HAS_ACCOUNT = "has_account"
    HAS_AVATAR = "has_avatar"
    HAS_URL = "has_url"
    HAS_BIO = "has_bio"
    HAS_LOCATION = "has_location"
    HAS_CARRIER = "has_carrier"
    HAS_LINE_TYPE = "has_line_type"
    COMMITTED_AT = "committed_at"  # a dated commit by this account
    LOCATED_IN = "located_in"
    WORKS_AT = "works_at"
    STUDIES_AT = "studies_at"
    MEMBER_OF = "member_of"
    OWNS_DOMAIN = "owns_domain"
    PUBLISHED_KEY = "published_key"
    APPEARED_IN_BREACH = "appeared_in_breach"
    MENTIONED_IN = "mentioned_in"
    REGISTERED_ON = "registered_on"  # this email has an account on that site
    LINKED_FROM = "linked_from"  # a personal page links to a profile


# Fields that carry an entity id; the rest are literals.
ENTITY_OBJECT_PREDICATES = frozenset(
    {
        Predicate.SAME_AS, Predicate.HAS_NAME, Predicate.HAS_EMAIL, Predicate.HAS_PHONE,
        Predicate.HAS_ACCOUNT, Predicate.HAS_AVATAR, Predicate.HAS_URL,
        Predicate.HAS_LOCATION, Predicate.LOCATED_IN, Predicate.WORKS_AT,
        Predicate.STUDIES_AT, Predicate.MEMBER_OF, Predicate.OWNS_DOMAIN,
        Predicate.PUBLISHED_KEY, Predicate.APPEARED_IN_BREACH, Predicate.MENTIONED_IN,
        Predicate.REGISTERED_ON, Predicate.LINKED_FROM,
    }
)


class SourceRef(BaseModel):
    """Where a claim came from. `id` is the independence unit for corroboration."""

    model_config = ConfigDict(extra="forbid")

    id: str  # module name, e.g. "gravatar"
    url: str = ""
    method: str = "http"  # http | local | inferred | human
    retrieved_at: datetime = Field(default_factory=_now)
    reliability: float = 1.0  # 0..1, per-source trust multiplier

    @model_validator(mode="after")
    def _check(self) -> "SourceRef":
        if not 0.0 <= self.reliability <= 1.0:
            raise ValueError("reliability must be within 0..1")
        return self


def claim_id(subject_id: str, predicate: Predicate, target: str, source_id: str) -> str:
    """Stable fingerprint: the same source asserting the same thing twice is one claim."""
    raw = f"{subject_id}\x00{Predicate(predicate).value}\x00{target}\x00{source_id}"
    return "clm_" + hashlib.sha256(raw.encode()).hexdigest()[:16]


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = ""
    subject_id: str
    predicate: Predicate
    object_id: str | None = None  # set when the object is an entity
    value: str | None = None  # set when the object is a literal
    basis: Basis
    match: Match = Match.EXACT
    source: SourceRef
    raw: str = ""  # the snippet/JSON that proves it, for the audit trail
    status: Status = Status.UNSET
    first_seen: datetime = Field(default_factory=_now)
    last_seen: datetime = Field(default_factory=_now)
    observations: int = 1

    @model_validator(mode="after")
    def _exactly_one_target(self) -> "Claim":
        if (self.object_id is None) == (self.value is None):
            raise ValueError("a claim needs exactly one of object_id or value")
        if not self.id:
            target = self.object_id if self.object_id is not None else str(self.value)
            self.id = claim_id(self.subject_id, self.predicate, target, self.source.id)
        return self

    @model_validator(mode="after")
    def _entity_target_ok(self) -> "Claim":
        if self.predicate in ENTITY_OBJECT_PREDICATES and self.object_id is None:
            raise ValueError(f"{self.predicate} needs an object_id, not a literal")
        return self

    @property
    def target(self) -> str:
        return self.object_id if self.object_id is not None else str(self.value)

    def corroborate(self, other: "Claim") -> None:
        """Fold a repeated observation of the same claim into this one."""
        self.observations += other.observations
        self.last_seen = max(self.last_seen, other.last_seen)
        self.first_seen = min(self.first_seen, other.first_seen)
        if len(other.raw) > len(self.raw):
            self.raw = other.raw
