"""Storage for the evidence graph.

Deliberately narrow. A store can create/read entities and claims, fold a repeat
observation into an existing claim, and record a run. It cannot interpret
anything: no scoring, no planning, no dedupe beyond the primary key. That keeps
SQLite-for-one-analyst and Postgres-for-the-VM interchangeable, and keeps the
interesting logic testable without a database.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..model import Assessment, Claim, Entity, Kind, Status


class Store:
    """The interface the runner depends on."""

    def put_entity(self, entity: Entity) -> Entity:  # pragma: no cover - interface
        raise NotImplementedError

    def get_entity(self, entity_id: str) -> Entity | None:  # pragma: no cover
        raise NotImplementedError

    def put_claim(self, claim: Claim) -> Claim:  # pragma: no cover
        raise NotImplementedError

    def get_claim(self, claim_id: str) -> Claim | None:  # pragma: no cover
        raise NotImplementedError

    def claims_for(self, subject_id: str) -> list[Claim]:  # pragma: no cover
        raise NotImplementedError

    def assess(self, subject_id: str, predicate: str, target: str) -> Assessment:  # pragma: no cover
        raise NotImplementedError

    def set_status(self, claim_id: str, status: Status) -> None:  # pragma: no cover
        raise NotImplementedError

    def entities_of_kind(self, kind: Kind) -> list[Entity]:  # pragma: no cover
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover
        raise NotImplementedError


def score_of(assessment: Assessment) -> float:
    return assessment.score


__all__ = ["Store", "score_of", "Sequence"]
