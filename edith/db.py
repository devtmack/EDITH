"""SQLite storage. One file, one user: cases, the jobs that ran on them, and findings."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    query       TEXT NOT NULL,
    parent_id   INTEGER REFERENCES cases(id) ON DELETE SET NULL,
    note        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    module      TEXT NOT NULL,
    status      TEXT NOT NULL,          -- queued | running | done | failed | skipped
    message     TEXT NOT NULL DEFAULT '',
    stats       TEXT NOT NULL DEFAULT '{}',
    created_at  TEXT NOT NULL,
    started_at  TEXT,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS findings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    job_id      INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    module      TEXT NOT NULL,
    site        TEXT NOT NULL,
    url         TEXT NOT NULL DEFAULT '',
    confidence  TEXT NOT NULL,          -- high | medium | low
    summary     TEXT NOT NULL DEFAULT '',
    data        TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS cache (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    fetched_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_case ON jobs(case_id);
CREATE INDEX IF NOT EXISTS idx_findings_case ON findings(case_id);
"""


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Database:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self.tx() as c:
            c.execute("PRAGMA foreign_keys = ON")
            if path != ":memory:":
                c.execute("PRAGMA journal_mode = WAL")
            c.executescript(SCHEMA)
        # Jobs left running by a crash or restart will never finish.
        with self.tx() as c:
            c.execute(
                "UPDATE jobs SET status='failed', message='Interrupted by a restart', finished_at=? "
                "WHERE status IN ('queued','running')",
                (now(),),
            )

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    # cases
    def create_case(self, kind: str, query: str, parent_id: int | None = None) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO cases(kind, query, parent_id, created_at) VALUES (?,?,?,?)",
                (kind, query, parent_id, now()),
            )
            return int(cur.lastrowid)

    def get_case(self, case_id: int) -> dict | None:
        with self.tx() as c:
            row = c.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
            return dict(row) if row else None

    def list_cases(self, limit: int = 100) -> list[dict]:
        sql = """
            SELECT c.*,
              (SELECT COUNT(*) FROM findings f WHERE f.case_id=c.id) AS finding_count,
              (SELECT COUNT(*) FROM jobs j WHERE j.case_id=c.id AND j.status IN ('queued','running')) AS active
            FROM cases c ORDER BY c.id DESC LIMIT ?"""
        with self.tx() as c:
            return [dict(r) for r in c.execute(sql, (limit,)).fetchall()]

    def child_cases(self, case_id: int) -> list[dict]:
        with self.tx() as c:
            rows = c.execute("SELECT * FROM cases WHERE parent_id=? ORDER BY id", (case_id,))
            return [dict(r) for r in rows.fetchall()]

    def cases_with_query(self, kind: str, query: str) -> int:
        with self.tx() as c:
            return c.execute("SELECT COUNT(*) FROM cases WHERE kind=? AND query=?", (kind, query)).fetchone()[0]

    def delete_case(self, case_id: int) -> None:
        with self.tx() as c:
            c.execute("PRAGMA foreign_keys = ON")
            c.execute("DELETE FROM cases WHERE id=?", (case_id,))

    def set_note(self, case_id: int, note: str) -> None:
        with self.tx() as c:
            c.execute("UPDATE cases SET note=? WHERE id=?", (note, case_id))

    # jobs
    def create_job(self, case_id: int, module: str, status: str = "queued", message: str = "") -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO jobs(case_id, module, status, message, created_at) VALUES (?,?,?,?,?)",
                (case_id, module, status, message, now()),
            )
            return int(cur.lastrowid)

    def start_job(self, job_id: int) -> None:
        with self.tx() as c:
            c.execute("UPDATE jobs SET status='running', started_at=? WHERE id=?", (now(), job_id))

    def finish_job(self, job_id: int, status: str, message: str = "", stats: dict | None = None) -> None:
        with self.tx() as c:
            c.execute(
                "UPDATE jobs SET status=?, message=?, stats=?, finished_at=? WHERE id=?",
                (status, message, json.dumps(stats or {}), now(), job_id),
            )

    def jobs_for(self, case_id: int) -> list[dict]:
        with self.tx() as c:
            rows = c.execute("SELECT * FROM jobs WHERE case_id=? ORDER BY id", (case_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["stats"] = json.loads(d["stats"] or "{}")
            out.append(d)
        return out

    # findings
    def add_findings(self, case_id: int, job_id: int, module: str, findings: list[Any]) -> None:
        with self.tx() as c:
            c.executemany(
                "INSERT INTO findings(case_id, job_id, module, site, url, confidence, summary, data) "
                "VALUES (?,?,?,?,?,?,?,?)",
                [
                    (case_id, job_id, module, f.site, f.url, f.confidence, f.summary, json.dumps(f.data))
                    for f in findings
                ],
            )

    def findings_for(self, case_id: int) -> list[dict]:
        with self.tx() as c:
            rows = c.execute(
                "SELECT * FROM findings WHERE case_id=? ORDER BY module, "
                "CASE confidence WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, site",
                (case_id,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["data"] = json.loads(d["data"] or "{}")
            out.append(d)
        return out

    def get_finding(self, finding_id: int) -> dict | None:
        with self.tx() as c:
            row = c.execute("SELECT * FROM findings WHERE id=?", (finding_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["data"] = json.loads(d["data"] or "{}")
        return d

    # cache: small key/value store for API responses (breach catalog, lookups)
    def cache_get(self, key: str, max_age: float) -> Any | None:
        with self.tx() as c:
            row = c.execute("SELECT value, fetched_at FROM cache WHERE key=?", (key,)).fetchone()
        if not row or time.time() - row["fetched_at"] > max_age:
            return None
        return json.loads(row["value"])

    def cache_set(self, key: str, value: Any) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO cache(key, value, fetched_at) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, fetched_at=excluded.fetched_at",
                (key, json.dumps(value), time.time()),
            )
