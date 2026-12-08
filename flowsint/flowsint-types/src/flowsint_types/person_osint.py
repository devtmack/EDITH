"""Entity types written by the EDITH engine enrichers (flowsint_enrichers/person_osint).

Flowsint merges a node on (type, nodeLabel, sketch) (core/graph/repository.py,
_build_node_query), not on the primary field. So every type here builds nodeLabel
from a stable key (`platform:handle`, `email:address`, `person:<engine id>`, ...),
never from a display name: renaming a person must not fork the node and orphan its
edges. Display names go in `display_name`.

Each type carries the EDITH engine's provenance for the claim that produced it:
`confidence` (0..1), `confidence_label` (confirmed | likely | possible | weak |
rejected), `review_state` (the owner's yes / no / maybe), the source module and URL,
and the engine's ids so a mark made on the canvas can be sent back to the engine.
"""

import re
from typing import List, Literal, Optional, Self

from pydantic import Field, model_validator

from .flowsint_base import FlowsintType
from .registry import flowsint_type
from .social_account import SocialAccount

ReviewState = Literal["unset", "yes", "no", "maybe"]


def _norm(value: str) -> str:
    """Lower case, single spaces: the key part of a label for free text."""
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


class _Provenance:
    """Fields every EDITH engine entity carries (mixed into each type below)."""

    engine_id: Optional[str] = Field(
        None, description="Entity id in the EDITH engine", title="Engine id"
    )
    confidence: Optional[float] = Field(
        None, description="Engine score, 0 to 1", title="Confidence"
    )
    confidence_label: Optional[str] = Field(
        None,
        description="confirmed, likely, possible, weak or rejected",
        title="Confidence label",
    )
    review_state: Optional[ReviewState] = Field(
        None, description="Your mark: yes, no, maybe or unset", title="Review"
    )
    source_module: Optional[str] = Field(
        None, description="Engine source that found it", title="Source"
    )
    source_url: Optional[str] = Field(
        None, description="Where the source saw it", title="Source URL"
    )
    observed_at: Optional[str] = Field(
        None, description="When the engine saw it", title="Observed at"
    )
    source_query: Optional[str] = Field(
        None, description="The search that found it", title="Found from"
    )
    source_claim_ids: Optional[List[str]] = Field(
        None,
        description="Engine claim ids behind this node, for sending marks back",
        title="Claim ids",
    )


@flowsint_type
class PersonAccount(_Provenance, SocialAccount):
    """A profile on one platform, keyed by platform and handle."""

    pretty_name: Optional[str] = Field(
        None, description="Display name on the profile", title="Name"
    )

    @model_validator(mode="before")
    @classmethod
    def _stash(cls, data):
        if (
            isinstance(data, dict)
            and data.get("display_name")
            and not data.get("pretty_name")
        ):
            data = {**data, "pretty_name": data["display_name"]}
        return data

    @model_validator(mode="after")
    def compute_label(self) -> Self:
        handle = (
            self.username.value
            if self.username and self.username.value
            else (self.id or "unknown")
        )
        platform = (self.platform or "unknown").lower()
        self.nodeLabel = f"{platform}:{handle}"
        self.display_name = self.pretty_name or self.display_name
        return self

    @classmethod
    def detect(cls, line: str) -> bool:
        return False


@flowsint_type
class PersonEmail(_Provenance, FlowsintType):
    """An email address the engine found."""

    email: str = Field(
        ...,
        description="Email address",
        title="Email",
        json_schema_extra={"primary": True},
    )

    @model_validator(mode="after")
    def compute_label(self) -> Self:
        self.nodeLabel = f"email:{self.email.strip().lower()}"
        return self

    @classmethod
    def detect(cls, line: str) -> bool:
        return False


@flowsint_type
class PersonPhone(_Provenance, FlowsintType):
    """A phone number (E.164) the engine found."""

    number: str = Field(
        ...,
        description="Phone number, E.164",
        title="Number",
        json_schema_extra={"primary": True},
    )
    country: Optional[str] = Field(
        None, description="ISO 3166 country code", title="Country"
    )
    carrier: Optional[str] = Field(None, description="Carrier", title="Carrier")

    @model_validator(mode="after")
    def compute_label(self) -> Self:
        self.nodeLabel = f"phone:{re.sub(r'[^0-9+]', '', self.number)}"
        return self

    @classmethod
    def detect(cls, line: str) -> bool:
        return False


@flowsint_type
class PersonPerson(_Provenance, FlowsintType):
    """A person (a name) as the engine identifies them, keyed by the engine's id."""

    person_id: str = Field(
        ...,
        description="Engine id of the person",
        title="Person id",
        json_schema_extra={"primary": True},
    )
    full_name: Optional[str] = Field(None, description="Name", title="Name")

    @model_validator(mode="after")
    def compute_label(self) -> Self:
        self.nodeLabel = f"person:{self.person_id}"
        return self

    @classmethod
    def detect(cls, line: str) -> bool:
        return False


@flowsint_type
class PersonLocation(_Provenance, FlowsintType):
    """A place as a source gave it ("Richmond, VA"); no street is invented."""

    place: str = Field(
        ...,
        description="Place, as reported",
        title="Place",
        json_schema_extra={"primary": True},
    )
    latitude: Optional[float] = Field(None, title="Latitude")
    longitude: Optional[float] = Field(None, title="Longitude")

    @model_validator(mode="after")
    def compute_label(self) -> Self:
        self.nodeLabel = f"place:{_norm(self.place)}"
        return self

    @classmethod
    def detect(cls, line: str) -> bool:
        return False


@flowsint_type
class PersonOrganization(_Provenance, FlowsintType):
    """A company, school or other organisation a source names."""

    name: str = Field(
        ...,
        description="Organisation",
        title="Name",
        json_schema_extra={"primary": True},
    )

    @model_validator(mode="after")
    def compute_label(self) -> Self:
        self.nodeLabel = f"org:{_norm(self.name)}"
        return self

    @classmethod
    def detect(cls, line: str) -> bool:
        return False


@flowsint_type
class PersonBreach(_Provenance, FlowsintType):
    """A data breach an identifier appears in (name, date, size, exposed data types)."""

    name: str = Field(
        ...,
        description="Breach name",
        title="Breach",
        json_schema_extra={"primary": True},
    )
    breachdate: Optional[str] = Field(None, title="Breach date")
    pwncount: Optional[int] = Field(None, title="Accounts")
    dataclasses: Optional[List[str]] = Field(None, title="Exposed data")

    @model_validator(mode="after")
    def compute_label(self) -> Self:
        self.nodeLabel = f"breach:{_norm(self.name)}"
        return self

    @classmethod
    def detect(cls, line: str) -> bool:
        return False
