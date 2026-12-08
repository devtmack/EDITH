"""SQLite implementation. One file, WAL, no server.

The schema is the graph: `entities` are nodes, `claims` are edges (or literal
assertions when the object is a value rather than an entity). `runs` and
`run_steps` are the audit log of how the graph was grown, which is what makes an
expansion reproducible and explainable after the fact.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from ..model import Assessment, Basis, Claim, Entity, Kind, Predicate, SourceRef, Status, assess
from .base import Store

SCHEMA = """
CREATE TABLE IF NOT EXISTS entities (
    id         TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,
    value      TEXT NOT NULL,
    display    TEXT NOT NULL DEFAULT '',
    attrs      TEXT NOT NULL DEFAULT '{}',
    first_seen TEXT NOT NULL,
    last_seen  TEXT NOT NULL,
    UNIQUE (kind, value)
);

CREATE TABLE IF NOT EXISTS claims (
    id           TEXT PRIMARY KEY,
    subject_id   TEXT NOT NULL,
    predicate    TEXT NOT NULL,
    object_id    TEXT,
    value        TEXT,
    basis        TEXT NOT NULL,
    match        TEXT NOT NULL DEFAULT 'exact',
    source_reliability REAL NOT NULL DEFAULT 1.0,
    source_id    TEXT NOT NULL,
    source_url   TEXT NOT NULL DEFAULT '',
    source_method TEXT NOT NULL DEFAULT 'http',
    retrieved_at TEXT NOT NULL,
    raw          TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'unset',
    first_seen   TEXT NOT NULL,
    last_seen    TEXT NOT NULL,
    observations INTEGER NOT NULL DEFAULT 1,
    CHECK ((object_id IS NULL) <> (value IS NULL))
);

CREATE INDEX IF NOT EXISTS idx_claims_subject ON claims (subject_id);
CREATE INDEX IF NOT EXISTS idx_claims_object ON claims (object_id);
CREATE INDEX IF NOT EXISTS idx_claims_source ON claims (source_id);

CREATE TABLE IF NOT EXISTS source_cache (
    key        TEXT PRIMARY KEY,
    payload    TEXT NOT NULL,
    fetched_at REAL NOT NULL,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id         TEXT PRIMARY KEY,
    seed_id    TEXT NOT NULL,
    status     TEXT NOT NULL,
    reason     TEXT NOT NULL DEFAULT '',
    config     TEXT NOT NULL DEFAULT '{}',
    started_at TEXT NOT NULL,
    finished_at TEXT,
    report     TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS run_steps (
    run_id      TEXT NOT NULL,
    seq         INTEGER NOT NULL,
    entity_id   TEXT NOT NULL,
    depth       INTEGER NOT NULL,
    source_id   TEXT NOT NULL,
    new_claims  INTEGER NOT NULL DEFAULT 0,
    new_entities INTEGER NOT NULL DEFAULT 0,
    at          TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dt(value: str | None) -> datetime:
    return datetime.fromisoformat(value) if value else _now()


class SqliteStore(Store):
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(SCHEMA)
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA foreign_keys=ON")
            columns = {r[1] for r in self._db.execute("PRAGMA table_info(claims)")}
            if "match" not in columns:  # database predates the match dimension
                self._db.execute(
                    "ALTER TABLE claims ADD COLUMN match TEXT NOT NULL DEFAULT 'exact'"
                )
            if "source_reliability" not in columns:  # database predates reliability
                self._db.execute(
                    "ALTER TABLE claims ADD COLUMN source_reliability REAL NOT NULL DEFAULT 1.0"
                )

    # --- entities ---------------------------------------------------------
    def put_entity(self, entity: Entity) -> Entity:
        with self._lock:
            row = self._db.execute("SELECT * FROM entities WHERE id = ?", (entity.id,)).fetchone()
            if row is None:
                self._db.execute(
                    "INSERT INTO entities (id, kind, value, display, attrs, first_seen, last_seen)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (
                        entity.id, entity.kind.value, entity.value, entity.display,
                        json.dumps(entity.attrs, default=str),
                        entity.first_seen.isoformat(), entity.last_seen.isoformat(),
                    ),
                )
                self._db.commit()
                return entity
            # Keep the richer display/attrs, refresh last_seen.
            merged = Entity.model_validate(
                {
                    "id": row["id"], "kind": row["kind"], "value": row["value"],
                    "display": entity.display or row["display"],
                    "attrs": {**json.loads(row["attrs"]), **entity.attrs},
                    "first_seen": _dt(row["first_seen"]),
                    "last_seen": max(_dt(row["last_seen"]), entity.last_seen),
                }
            )
            self._db.execute(
                "UPDATE entities SET display=?, attrs=?, last_seen=? WHERE id=?",
                (merged.display, json.dumps(merged.attrs, default=str), merged.last_seen.isoformat(), merged.id),
            )
            self._db.commit()
            return merged

    def get_entity(self, entity_id: str) -> Entity | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM entities WHERE id = ?", (entity_id,)).fetchone()
        return self._entity(row) if row else None

    def entities_of_kind(self, kind: Kind) -> list[Entity]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM entities WHERE kind = ?", (Kind(kind).value,)).fetchall()
        return [self._entity(r) for r in rows]

    def all_entities(self) -> list[Entity]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM entities ORDER BY first_seen").fetchall()
        return [self._entity(r) for r in rows]

    @staticmethod
    def _entity(row: sqlite3.Row) -> Entity:
        return Entity.model_validate(
            {
                "id": row["id"], "kind": row["kind"], "value": row["value"],
                "display": row["display"], "attrs": json.loads(row["attrs"]),
                "first_seen": _dt(row["first_seen"]), "last_seen": _dt(row["last_seen"]),
            }
        )

    def delete_entity(self, entity_id: str) -> dict[str, int]:
        """Remove a node and every claim that touches it. Returns what was removed.

        Claims are deleted in both directions: a claim *about* the entity and a claim
        *by* it. Leaving either would resurrect the node on the next profile build.
        """
        with self._lock:
            claims = self._db.execute(
                "DELETE FROM claims WHERE subject_id = ? OR object_id = ?",
                (entity_id, entity_id),
            ).rowcount
            entity = self._db.execute("DELETE FROM entities WHERE id = ?", (entity_id,)).rowcount
            self._db.commit()
        return {"entities": entity, "claims": claims}

    # --- claims -----------------------------------------------------------
    def put_claim(self, claim: Claim) -> Claim:
        """Insert, or fold a repeat observation into the existing claim.

        The human `status` is never touched by an ingest: a rejection must
        survive a re-run.
        """
        with self._lock:
            self._db.execute(
                """INSERT INTO claims (id, subject_id, predicate, object_id, value, basis, match,
                        source_reliability, source_id, source_url, source_method, retrieved_at, raw, status,
                        first_seen, last_seen, observations)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                        observations = claims.observations + excluded.observations,
                        last_seen = excluded.last_seen,
                        raw = CASE WHEN length(excluded.raw) > length(claims.raw)
                                   THEN excluded.raw ELSE claims.raw END""",
                (
                    claim.id, claim.subject_id, claim.predicate.value, claim.object_id,
                    claim.value, claim.basis.value, claim.match.value,
                    claim.source.reliability, claim.source.id, claim.source.url,
                    claim.source.method, claim.source.retrieved_at.isoformat(), claim.raw,
                    claim.status.value, claim.first_seen.isoformat(), claim.last_seen.isoformat(),
                    claim.observations,
                ),
            )
            self._db.commit()
            stored = self.get_claim(claim.id)
        return stored or claim

    def get_claim(self, claim_id: str) -> Claim | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        return self._claim(row) if row else None

    def claims_for(self, subject_id: str) -> list[Claim]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM claims WHERE subject_id = ? ORDER BY first_seen", (subject_id,)
            ).fetchall()
        return [self._claim(r) for r in rows]

    def all_claims(self) -> list[Claim]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM claims ORDER BY first_seen").fetchall()
        return [self._claim(r) for r in rows]

    def claims_about(self, object_id: str) -> list[Claim]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM claims WHERE object_id = ? ORDER BY first_seen", (object_id,)
            ).fetchall()
        return [self._claim(r) for r in rows]

    @staticmethod
    def _claim(row: sqlite3.Row) -> Claim:
        return Claim.model_validate(
            {
                "id": row["id"], "subject_id": row["subject_id"], "predicate": row["predicate"],
                "object_id": row["object_id"], "value": row["value"], "basis": row["basis"],
                "match": row["match"],
                "source": SourceRef(
                    id=row["source_id"], url=row["source_url"], method=row["source_method"],
                    retrieved_at=_dt(row["retrieved_at"]), reliability=row["source_reliability"],
                ),
                "raw": row["raw"], "status": row["status"],
                "first_seen": _dt(row["first_seen"]), "last_seen": _dt(row["last_seen"]),
                "observations": row["observations"],
            }
        )

    def assess(self, subject_id: str, predicate: str, target: str) -> Assessment:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM claims WHERE subject_id = ? AND predicate = ?"
                " AND (object_id = ? OR value = ?)",
                (subject_id, Predicate(predicate).value, target, target),
            ).fetchall()
        return assess([self._claim(r) for r in rows])

    def set_status(self, claim_id: str, status: Status) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE claims SET status = ? WHERE id = ?", (Status(status).value, claim_id)
            )
            self._db.commit()

    def seed_claim(self, claim_id: str, subject_id: str, predicate: Predicate, value: str,
                   basis: Basis = Basis.HUMAN) -> Claim:
        """Record an analyst assertion directly (e.g. 'these two are one person')."""
        c = Claim(
            subject_id=subject_id, predicate=predicate, value=value, basis=basis,
            source=SourceRef(id="analyst", method="human"),
        )
        return self.put_claim(c)

    # --- runs -------------------------------------------------------------
    def start_run(self, run_id: str, seed_id: str, config: dict[str, object]) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO runs (id, seed_id, status, config, started_at) VALUES (?,?,?,?,?)",
                (run_id, seed_id, "running", json.dumps(config, default=str), _now().isoformat()),
            )
            self._db.commit()

    def step(self, run_id: str, seq: int, entity_id: str, depth: int, source_id: str,
             new_claims: int, new_entities: int) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO run_steps (run_id, seq, entity_id, depth, source_id,"
                " new_claims, new_entities, at) VALUES (?,?,?,?,?,?,?,?)",
                (run_id, seq, entity_id, depth, source_id, new_claims, new_entities, _now().isoformat()),
            )
            self._db.commit()

    def finish_run(self, run_id: str, status: str, reason: str, report: dict[str, object]) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE runs SET status=?, reason=?, finished_at=?, report=? WHERE id=?",
                (status, reason, _now().isoformat(), json.dumps(report, default=str), run_id),
            )
            self._db.commit()

    def list_runs(self, limit: int = 50) -> list[dict[str, object]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, seed_id, status, reason, started_at, finished_at, report"
                " FROM runs ORDER BY started_at DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
        return [
            {
                "run_id": row["id"], "seed_id": row["seed_id"], "status": row["status"],
                "reason": row["reason"], "started_at": row["started_at"],
                "finished_at": row["finished_at"], "report": json.loads(row["report"]),
            }
            for row in rows
        ]

    def fail_stale_runs(self) -> int:
        """Mark runs left 'running' by a previous process. One engine, one process."""
        with self._lock:
            cursor = self._db.execute(
                "UPDATE runs SET status='error', reason='interrupted by a restart',"
                " finished_at=? WHERE status='running'",
                (_now().isoformat(),),
            )
            self._db.commit()
        return cursor.rowcount

    def get_run(self, run_id: str) -> dict[str, object] | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"], "seed_id": row["seed_id"], "status": row["status"],
            "reason": row["reason"], "config": json.loads(row["config"]),
            "started_at": row["started_at"], "finished_at": row["finished_at"],
            "report": json.loads(row["report"]),
        }

    # --- source cache -----------------------------------------------------
    def cache_get(self, key: str) -> dict[str, object] | None:
        import time

        with self._lock:
            row = self._db.execute(
                "SELECT payload FROM source_cache WHERE key = ? AND expires_at > ?",
                (key, time.time()),
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def cache_set(self, key: str, payload: dict[str, object], ttl: int) -> None:
        import time

        now = time.time()
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO source_cache (key, payload, fetched_at, expires_at)"
                " VALUES (?,?,?,?)",
                (key, json.dumps(payload, default=str), now, now + max(0, ttl)),
            )
            self._db.commit()

    def cache_clear(self) -> None:
        with self._lock:
            self._db.execute("DELETE FROM source_cache")
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()
