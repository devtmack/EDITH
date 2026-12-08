"""Saved people: one profile per person, the identifiers that belong to them, the
links between those identifiers, and facts about them. Persists across lookups, so a
later search of the same person starts from what is already known.

Shape of the data
- identifiers: one row per distinct username, email, phone, IP, name, account or
  link. Global, so the same email can sit on two profiles until you decide which
  person it belongs to.
- profile_identifiers: many-to-many between profiles and identifiers. Each pairing
  carries its sources and a confirm state.
- identifier_links: edges between identifiers (this email registered this username,
  this username logged in from this IP). Undirected, many-to-many, with sources and
  a confirm state.
- facts: anything else about a person (location, employer, a breach name, a note),
  with sources and a confirm state.

Confirm states: unset (default), yes, no, maybe. A "no" is kept, not deleted, so a
later lookup that finds the same thing again doesn't bring it back as new.

Security
- Every value that says something about a person is encrypted with AES-256-GCM
  (labels, notes, identifier values, facts, sources). What stays readable is
  structure: row ids, identifier kinds, link relation names, confirm states and
  timestamps.
- Lookups by value use keyed blind indexes (HMAC-SHA256), so equal values can be
  found without storing them. Someone holding only the database file can tell that
  two rows hold the same value, never what it is.
- Ciphertexts are bound to their row, so values can't be swapped between rows.
- The store refuses to open with a different key than it was created with.
- Freed pages are zeroed (secure_delete), and the file is created owner-only (0600).
- No face or biometric matching: links come from identifiers, metadata and your
  own confirmations.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..inputs import InvalidQuery
from .crypto import Cipher, DecryptError, ProfileKeyError
from .identifiers import normalize_identifier

CONFIRM_STATES = ("unset", "yes", "no", "maybe")
RELATION_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
ATTRIBUTE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
MAX_LABEL = 200
MAX_NOTES = 20_000
MAX_FACT = 4_000
MAX_SOURCES = 50  # per row; the oldest drop off first
MAX_CONTEXT = 200  # case identifiers weighed when narrowing who a search could be
KEY_CHECK = b"EDITH profile store key check v1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS profiles (
    id          TEXT PRIMARY KEY,
    label       BLOB NOT NULL,
    notes       BLOB NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS identifiers (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    idx         BLOB NOT NULL UNIQUE,
    value       BLOB NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS profile_identifiers (
    profile_id    TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    identifier_id TEXT NOT NULL REFERENCES identifiers(id) ON DELETE CASCADE,
    confirm       TEXT NOT NULL DEFAULT 'unset' CHECK (confirm IN ('unset','yes','no','maybe')),
    sources       BLOB NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    confirmed_at  TEXT,
    PRIMARY KEY (profile_id, identifier_id)
);
CREATE TABLE IF NOT EXISTS identifier_links (
    id          TEXT PRIMARY KEY,
    a_id        TEXT NOT NULL REFERENCES identifiers(id) ON DELETE CASCADE,
    b_id        TEXT NOT NULL REFERENCES identifiers(id) ON DELETE CASCADE,
    relation    TEXT NOT NULL,
    confirm     TEXT NOT NULL DEFAULT 'unset' CHECK (confirm IN ('unset','yes','no','maybe')),
    sources     BLOB NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    confirmed_at TEXT,
    UNIQUE (a_id, b_id, relation),
    CHECK (a_id < b_id)
);
CREATE TABLE IF NOT EXISTS facts (
    id          TEXT PRIMARY KEY,
    profile_id  TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    idx         BLOB NOT NULL,
    body        BLOB NOT NULL,
    sources     BLOB NOT NULL,
    confirm     TEXT NOT NULL DEFAULT 'unset' CHECK (confirm IN ('unset','yes','no','maybe')),
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    confirmed_at TEXT,
    UNIQUE (profile_id, idx)
);
CREATE INDEX IF NOT EXISTS idx_pi_identifier ON profile_identifiers(identifier_id);
CREATE INDEX IF NOT EXISTS idx_links_a ON identifier_links(a_id);
CREATE INDEX IF NOT EXISTS idx_links_b ON identifier_links(b_id);
CREATE INDEX IF NOT EXISTS idx_facts_profile ON facts(profile_id);
"""


class NotFound(LookupError):
    pass


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_id() -> str:
    return uuid.uuid4().hex


def _check_confirm(state: str) -> str:
    if state not in CONFIRM_STATES:
        raise ValueError(f"confirm must be one of {CONFIRM_STATES}, got {state!r}")
    return state


@dataclass(frozen=True)
class Source:
    """Where a piece of data came from."""

    module: str  # e.g. maigret, holehe, xposedornot, manual
    site: str = ""
    url: str = ""
    confidence: str = ""  # the finding's confidence when it was seen
    case_id: int | None = None
    finding_id: int | None = None
    note: str = ""
    seen_at: str = ""

    def key(self) -> tuple:
        return (self.module, self.site, self.url, self.case_id, self.finding_id, self.note)

    @classmethod
    def from_dict(cls, d: dict) -> Source:
        return cls(**{k: d.get(k) for k in cls.__dataclass_fields__ if k in d})


def _merge_sources(existing: list[Source], new: Source | None) -> list[Source]:
    if new is None:
        return existing
    if not new.seen_at:
        new = Source(**{**asdict(new), "seen_at": now()})
    out = [s for s in existing if s.key() != new.key()] + [new]
    return out[-MAX_SOURCES:]


@dataclass
class Identifier:
    id: str
    kind: str
    value: str


@dataclass
class ProfileIdentifier:
    identifier: Identifier
    confirm: str
    sources: list[Source]
    created_at: str
    updated_at: str
    confirmed_at: str | None
    shared_with: list[str] = field(default_factory=list)  # other profiles holding it


@dataclass
class Fact:
    id: str
    profile_id: str
    attribute: str
    value: str
    confirm: str
    sources: list[Source]
    created_at: str
    updated_at: str
    confirmed_at: str | None


@dataclass
class Link:
    id: str
    a: Identifier
    b: Identifier
    relation: str
    confirm: str
    sources: list[Source]
    created_at: str
    updated_at: str
    confirmed_at: str | None


@dataclass
class ProfileSummary:
    id: str
    label: str
    created_at: str
    updated_at: str
    identifier_count: int = 0
    fact_count: int = 0


@dataclass
class Profile:
    id: str
    label: str
    notes: str
    created_at: str
    updated_at: str
    identifiers: list[ProfileIdentifier] = field(default_factory=list)
    facts: list[Fact] = field(default_factory=list)


@dataclass
class ProfileMatch:
    """A saved profile that already holds the identifier being looked up."""

    profile: ProfileSummary
    confirm: str  # the confirm state of that identifier on that profile


@dataclass
class Candidate:
    """A saved person a search could be about, and the evidence for and against.

    `confirm` is the mark on the searched identifier itself, or "" when this person
    doesn't hold it and is only here through the case's other identifiers.
    `shared` counts the case's identifiers this person holds that are not marked no
    (the searched one included); `shared_yes` how many of those are marked yes;
    `against` how many the person holds marked no."""

    profile: ProfileSummary
    confirm: str
    shared: int = 0
    shared_yes: int = 0
    against: int = 0
    sources: int = 0


@dataclass
class Candidates:
    """Who a search could be about. A yes on the searched identifier pins a person
    (confirmed); a no rules them out; everything else is possible, best first."""

    confirmed: list[Candidate] = field(default_factory=list)
    possible: list[Candidate] = field(default_factory=list)
    ruled_out: list[Candidate] = field(default_factory=list)


@dataclass
class Graph:
    """A profile's identifiers, the links among them, and linked identifiers that are
    not on the profile yet (candidates to add)."""

    nodes: list[ProfileIdentifier]
    links: list[Link]
    outside: list[Identifier]


class ProfileStore:
    def __init__(self, path: str, master_key: bytes, default_region: str = "US"):
        self.path = path
        self.default_region = default_region
        self._c = Cipher(master_key)
        if path != ":memory:":
            p = Path(path)
            p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if not p.exists():
                os.close(os.open(p, os.O_CREAT | os.O_WRONLY, 0o600))
            os.chmod(p, 0o600)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self.tx() as c:
            c.execute("PRAGMA foreign_keys = ON")
            c.execute("PRAGMA secure_delete = ON")
            c.execute("PRAGMA temp_store = MEMORY")
            if path != ":memory:":
                c.execute("PRAGMA journal_mode = WAL")
            c.executescript(SCHEMA)
            self._check_key(c)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    # ---- key handling -----------------------------------------------------------

    def _check_key(self, c: sqlite3.Connection) -> None:
        row = c.execute("SELECT value FROM meta WHERE key='key_check'").fetchone()
        if row is None:
            has_data = c.execute("SELECT EXISTS(SELECT 1 FROM profiles) OR EXISTS(SELECT 1 FROM identifiers)").fetchone()[0]
            if has_data:
                raise ProfileKeyError("profile store has data but no key check; refusing to open")
            c.execute("INSERT INTO meta(key, value) VALUES ('key_check', ?)",
                      (self._c.encrypt(KEY_CHECK, "meta:key_check"),))
            return
        try:
            ok = self._c.decrypt(row["value"], "meta:key_check") == KEY_CHECK
        except DecryptError:
            ok = False
        if not ok:
            raise ProfileKeyError("EDITH_PROFILE_KEY is not the key this profile store was created with")

    def rotate_key(self, new_master_key: bytes) -> None:
        """Re-encrypt everything under a new key, in one transaction. Use if the old key
        may have leaked. Update EDITH_PROFILE_KEY to the new key right after."""
        new = Cipher(new_master_key)
        old = self._c
        with self.tx() as c:
            for r in c.execute("SELECT * FROM profiles").fetchall():
                c.execute("UPDATE profiles SET label=?, notes=? WHERE id=?", (
                    new.encrypt(old.decrypt(r["label"], f"profiles:label:{r['id']}"), f"profiles:label:{r['id']}"),
                    new.encrypt(old.decrypt(r["notes"], f"profiles:notes:{r['id']}"), f"profiles:notes:{r['id']}"),
                    r["id"]))
            for r in c.execute("SELECT * FROM identifiers").fetchall():
                aad = f"identifiers:value:{r['id']}"
                value = json.loads(old.decrypt(r["value"], aad))
                c.execute("UPDATE identifiers SET idx=?, value=? WHERE id=?",
                          (new.index("identifier", r["kind"], value["canonical"]),
                           new.encrypt(json.dumps(value).encode(), aad), r["id"]))
            for r in c.execute("SELECT * FROM profile_identifiers").fetchall():
                aad = f"profile_identifiers:sources:{r['profile_id']}:{r['identifier_id']}"
                c.execute("UPDATE profile_identifiers SET sources=? WHERE profile_id=? AND identifier_id=?",
                          (new.encrypt(old.decrypt(r["sources"], aad), aad), r["profile_id"], r["identifier_id"]))
            for r in c.execute("SELECT * FROM identifier_links").fetchall():
                aad = f"identifier_links:sources:{r['id']}:{r['a_id']}:{r['b_id']}"
                c.execute("UPDATE identifier_links SET sources=? WHERE id=?",
                          (new.encrypt(old.decrypt(r["sources"], aad), aad), r["id"]))
            for r in c.execute("SELECT * FROM facts").fetchall():
                baad = f"facts:body:{r['id']}:{r['profile_id']}"
                saad = f"facts:sources:{r['id']}:{r['profile_id']}"
                body = json.loads(old.decrypt(r["body"], baad))
                c.execute("UPDATE facts SET idx=?, body=?, sources=? WHERE id=?", (
                    new.index("fact", *_fact_key(body["attribute"], body["value"])),
                    new.encrypt(json.dumps(body).encode(), baad),
                    new.encrypt(old.decrypt(r["sources"], saad), saad), r["id"]))
            c.execute("UPDATE meta SET value=? WHERE key='key_check'", (new.encrypt(KEY_CHECK, "meta:key_check"),))
        self._c = new
        self._checkpoint()

    def _checkpoint(self) -> None:
        if self.path != ":memory:":
            with self._lock:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    # ---- encryption helpers ----------------------------------------------------

    def _enc_text(self, text: str, aad: str) -> bytes:
        return self._c.encrypt(text.encode(), aad)

    def _dec_text(self, blob: bytes, aad: str) -> str:
        return self._c.decrypt(blob, aad).decode()

    def _enc_sources(self, sources: list[Source], aad: str) -> bytes:
        return self._c.encrypt(json.dumps([asdict(s) for s in sources]).encode(), aad)

    def _dec_sources(self, blob: bytes, aad: str) -> list[Source]:
        return [Source.from_dict(d) for d in json.loads(self._c.decrypt(blob, aad))]

    # ---- profiles --------------------------------------------------------------

    def create_profile(self, label: str, notes: str = "") -> str:
        label, notes = _clean_label(label), _clean_notes(notes)
        pid, t = _new_id(), now()
        with self.tx() as c:
            c.execute("INSERT INTO profiles(id, label, notes, created_at, updated_at) VALUES (?,?,?,?,?)",
                      (pid, self._enc_text(label, f"profiles:label:{pid}"),
                       self._enc_text(notes, f"profiles:notes:{pid}"), t, t))
        return pid

    def update_profile(self, profile_id: str, label: str | None = None, notes: str | None = None) -> None:
        with self.tx() as c:
            self._require_profile(c, profile_id)
            if label is not None:
                c.execute("UPDATE profiles SET label=? WHERE id=?",
                          (self._enc_text(_clean_label(label), f"profiles:label:{profile_id}"), profile_id))
            if notes is not None:
                c.execute("UPDATE profiles SET notes=? WHERE id=?",
                          (self._enc_text(_clean_notes(notes), f"profiles:notes:{profile_id}"), profile_id))
            self._touch(c, profile_id)

    def delete_profile(self, profile_id: str) -> None:
        """Delete a profile, its facts and its identifier pairings. Identifiers no other
        profile holds are deleted too, with their links."""
        with self.tx() as c:
            self._require_profile(c, profile_id)
            ids = [r[0] for r in c.execute(
                "SELECT identifier_id FROM profile_identifiers WHERE profile_id=?", (profile_id,))]
            c.execute("DELETE FROM profiles WHERE id=?", (profile_id,))
            self._drop_orphans(c, ids)
        self._checkpoint()

    def list_profiles(self) -> list[ProfileSummary]:
        sql = """SELECT p.*,
                   (SELECT COUNT(*) FROM profile_identifiers pi WHERE pi.profile_id=p.id) AS n_ids,
                   (SELECT COUNT(*) FROM facts f WHERE f.profile_id=p.id) AS n_facts
                 FROM profiles p ORDER BY p.updated_at DESC, p.id"""
        with self.tx() as c:
            rows = c.execute(sql).fetchall()
        return [self._summary(r) for r in rows]

    def get_profile(self, profile_id: str) -> Profile:
        with self.tx() as c:
            r = self._require_profile(c, profile_id)
            p = Profile(id=r["id"], label=self._dec_text(r["label"], f"profiles:label:{r['id']}"),
                        notes=self._dec_text(r["notes"], f"profiles:notes:{r['id']}"),
                        created_at=r["created_at"], updated_at=r["updated_at"])
            rows = c.execute(
                "SELECT pi.*, i.kind, i.value FROM profile_identifiers pi JOIN identifiers i ON i.id=pi.identifier_id "
                "WHERE pi.profile_id=? ORDER BY i.kind, pi.created_at", (profile_id,)).fetchall()
            for row in rows:
                pi = self._profile_identifier(row)
                pi.shared_with = [x[0] for x in c.execute(
                    "SELECT profile_id FROM profile_identifiers WHERE identifier_id=? AND profile_id<>? "
                    "ORDER BY profile_id", (row["identifier_id"], profile_id))]
                p.identifiers.append(pi)
            p.facts = [self._fact(f) for f in c.execute(
                "SELECT * FROM facts WHERE profile_id=? ORDER BY created_at, id", (profile_id,)).fetchall()]
        p.facts.sort(key=lambda f: (f.attribute, f.created_at))
        return p

    def merge_profiles(self, keep_id: str, drop_id: str) -> None:
        """Fold one profile into another when they turn out to be the same person.
        Where both hold the same identifier or fact, sources are combined and the
        stronger confirm state wins (yes > no > maybe > unset)."""
        if keep_id == drop_id:
            raise ValueError("can't merge a profile into itself")
        with self.tx() as c:
            self._require_profile(c, keep_id)
            drop = self._require_profile(c, drop_id)
            for row in c.execute("SELECT pi.*, i.kind, i.value FROM profile_identifiers pi "
                                 "JOIN identifiers i ON i.id=pi.identifier_id WHERE pi.profile_id=?",
                                 (drop_id,)).fetchall():
                src = self._profile_identifier(row)
                self._upsert_pair(c, keep_id, row["identifier_id"], src.sources, src.confirm)
            for row in c.execute("SELECT * FROM facts WHERE profile_id=?", (drop_id,)).fetchall():
                f = self._fact(row)
                self._upsert_fact(c, keep_id, f.attribute, f.value, f.sources, f.confirm)
            drop_notes = self._dec_text(drop["notes"], f"profiles:notes:{drop_id}")
            if drop_notes.strip():
                keep = c.execute("SELECT notes FROM profiles WHERE id=?", (keep_id,)).fetchone()
                merged = self._dec_text(keep["notes"], f"profiles:notes:{keep_id}")
                merged = _clean_notes((merged + "\n\n" if merged.strip() else "") + drop_notes)
                c.execute("UPDATE profiles SET notes=? WHERE id=?",
                          (self._enc_text(merged, f"profiles:notes:{keep_id}"), keep_id))
            c.execute("DELETE FROM profiles WHERE id=?", (drop_id,))
            self._touch(c, keep_id)
        self._checkpoint()

    # ---- identifiers on a profile ------------------------------------------------

    def add_identifier(self, profile_id: str, kind: str, value: str, source: Source | None = None,
                       confirm: str | None = None) -> str:
        """Attach an identifier to a profile (creating it if new). Adding it again only
        adds the source; the confirm state is kept unless `confirm` is given.
        Returns the identifier id."""
        if confirm is not None:
            _check_confirm(confirm)
        with self.tx() as c:
            self._require_profile(c, profile_id)
            iid = self._upsert_identifier(c, kind, value)
            self._upsert_pair(c, profile_id, iid, _merge_sources([], source), confirm)
            self._touch(c, profile_id)
        return iid

    def set_identifier_confirm(self, profile_id: str, identifier_id: str, state: str) -> None:
        _check_confirm(state)
        t = now()
        with self.tx() as c:
            cur = c.execute("UPDATE profile_identifiers SET confirm=?, updated_at=?, confirmed_at=? "
                            "WHERE profile_id=? AND identifier_id=?",
                            (state, t, None if state == "unset" else t, profile_id, identifier_id))
            if cur.rowcount == 0:
                raise NotFound("that identifier isn't on that profile")
            self._touch(c, profile_id)

    def remove_identifier(self, profile_id: str, identifier_id: str) -> None:
        """Take an identifier off a profile entirely. To record that it is NOT this
        person (so it won't come back as new), set its confirm state to "no" instead."""
        with self.tx() as c:
            cur = c.execute("DELETE FROM profile_identifiers WHERE profile_id=? AND identifier_id=?",
                            (profile_id, identifier_id))
            if cur.rowcount == 0:
                raise NotFound("that identifier isn't on that profile")
            self._drop_orphans(c, [identifier_id])
            self._touch(c, profile_id)
        self._checkpoint()

    def find_identifier(self, kind: str, value: str) -> Identifier | None:
        n = normalize_identifier(kind, value, self.default_region)
        with self.tx() as c:
            r = c.execute("SELECT * FROM identifiers WHERE idx=?",
                          (self._c.index("identifier", n.kind, n.canonical),)).fetchone()
            return self._identifier(r) if r else None

    def find_profiles(self, kind: str, value: str) -> list[ProfileMatch]:
        """Saved profiles that already hold this identifier: the read-back when a new
        search is run on someone EDITH has seen before."""
        ident = self.find_identifier(kind, value)
        if ident is None:
            return []
        sql = """SELECT p.*, pi.confirm AS pi_confirm,
                   (SELECT COUNT(*) FROM profile_identifiers x WHERE x.profile_id=p.id) AS n_ids,
                   (SELECT COUNT(*) FROM facts f WHERE f.profile_id=p.id) AS n_facts
                 FROM profile_identifiers pi JOIN profiles p ON p.id=pi.profile_id
                 WHERE pi.identifier_id=?
                 ORDER BY CASE pi.confirm WHEN 'yes' THEN 0 WHEN 'maybe' THEN 1 WHEN 'unset' THEN 2 ELSE 3 END,
                          p.updated_at DESC"""
        with self.tx() as c:
            rows = c.execute(sql, (ident.id,)).fetchall()
        return [ProfileMatch(profile=self._summary(r), confirm=r["pi_confirm"]) for r in rows]

    def candidates(self, kind: str, value: str,
                   context: Iterable[tuple[str, str]] = ()) -> Candidates:
        """Which saved people this search could be about, narrowed by your marks.

        `kind`/`value` is the searched identifier. `context` is whatever else the case
        found (other usernames, emails, names); a person holding none of the searched
        identifier can still be possible through those. Values that don't validate are
        skipped, never echoed.

        - confirmed: the searched identifier is marked yes on that person.
        - ruled_out: it is marked no, or the person doesn't hold it and every case
          identifier they do hold is marked no.
        - possible: the rest. Maybe before unset before not-held, then more shared
          identifiers, then (to break ties) more of them marked yes, fewer marked
          no, more sources, most recently updated.
        """
        primary = self._index_of(kind, value)  # a bad search term is a 400, not an empty list
        roles: dict[bytes, bool] = {primary: True}
        for k, v in context:
            if len(roles) > MAX_CONTEXT:
                break
            try:
                roles.setdefault(self._index_of(k, v), False)
            except InvalidQuery:
                continue
        marks = "(" + ",".join("?" * len(roles)) + ")"
        with self.tx() as c:
            rows = c.execute(
                "SELECT pi.profile_id, pi.identifier_id, pi.confirm, pi.sources, i.idx FROM profile_identifiers pi "
                f"JOIN identifiers i ON i.id=pi.identifier_id WHERE i.idx IN {marks}", list(roles)).fetchall()
            by_profile: dict[str, list[sqlite3.Row]] = {}
            for r in rows:
                by_profile.setdefault(r["profile_id"], []).append(r)
            summaries = {}
            if by_profile:
                pmarks = "(" + ",".join("?" * len(by_profile)) + ")"
                summaries = {r["id"]: self._summary(r) for r in c.execute(
                    f"""SELECT p.*,
                          (SELECT COUNT(*) FROM profile_identifiers x WHERE x.profile_id=p.id) AS n_ids,
                          (SELECT COUNT(*) FROM facts f WHERE f.profile_id=p.id) AS n_facts
                        FROM profiles p WHERE p.id IN {pmarks}""", list(by_profile)).fetchall()}
            out = Candidates()
            for pid, hits in by_profile.items():
                cand = Candidate(profile=summaries[pid], confirm="")
                for r in hits:
                    if roles[bytes(r["idx"])]:
                        cand.confirm = r["confirm"]
                    if r["confirm"] == "no":
                        cand.against += 1
                        continue
                    cand.shared += 1
                    cand.shared_yes += r["confirm"] == "yes"
                    cand.sources += len(self._dec_sources(
                        r["sources"], f"profile_identifiers:sources:{pid}:{r['identifier_id']}"))
                if cand.confirm == "yes":
                    out.confirmed.append(cand)
                elif cand.confirm == "no" or not cand.shared:
                    out.ruled_out.append(cand)
                else:
                    out.possible.append(cand)
        for group in (out.confirmed, out.possible, out.ruled_out):
            group.sort(key=lambda x: x.profile.updated_at, reverse=True)
            group.sort(key=lambda x: (_CANDIDATE_ORDER[x.confirm], -x.shared, -x.shared_yes, x.against, -x.sources))
        return out

    def _index_of(self, kind: str, value: str) -> bytes:
        n = normalize_identifier(kind, value, self.default_region)
        return self._c.index("identifier", n.kind, n.canonical)

    # ---- links between identifiers ----------------------------------------------

    def link_identifiers(self, a_id: str, b_id: str, relation: str, source: Source | None = None,
                         confirm: str | None = None) -> str:
        """Record that two identifiers are connected (undirected). Returns the link id."""
        if not RELATION_RE.match(relation or ""):
            raise ValueError("relation must be lower_snake_case, e.g. registered_with")
        if a_id == b_id:
            raise ValueError("can't link an identifier to itself")
        if confirm is not None:
            _check_confirm(confirm)
        a_id, b_id = sorted((a_id, b_id))
        t = now()
        with self.tx() as c:
            for i in (a_id, b_id):
                if not c.execute("SELECT 1 FROM identifiers WHERE id=?", (i,)).fetchone():
                    raise NotFound(f"no identifier {i}")
            r = c.execute("SELECT * FROM identifier_links WHERE a_id=? AND b_id=? AND relation=?",
                          (a_id, b_id, relation)).fetchone()
            if r is None:
                lid = _new_id()
                aad = f"identifier_links:sources:{lid}:{a_id}:{b_id}"
                c.execute("INSERT INTO identifier_links(id, a_id, b_id, relation, confirm, sources, created_at, "
                          "updated_at, confirmed_at) VALUES (?,?,?,?,?,?,?,?,?)",
                          (lid, a_id, b_id, relation, confirm or "unset",
                           self._enc_sources(_merge_sources([], source), aad), t, t,
                           t if confirm and confirm != "unset" else None))
                return lid
            lid = r["id"]
            aad = f"identifier_links:sources:{lid}:{a_id}:{b_id}"
            sources = _merge_sources(self._dec_sources(r["sources"], aad), source)
            if confirm is None:
                state, confirmed_at = r["confirm"], r["confirmed_at"]
            else:
                state, confirmed_at = confirm, (None if confirm == "unset" else t)
            c.execute("UPDATE identifier_links SET sources=?, confirm=?, updated_at=?, confirmed_at=? WHERE id=?",
                      (self._enc_sources(sources, aad), state, t, confirmed_at, lid))
            return lid

    def set_link_confirm(self, link_id: str, state: str) -> None:
        _check_confirm(state)
        t = now()
        with self.tx() as c:
            cur = c.execute("UPDATE identifier_links SET confirm=?, updated_at=?, confirmed_at=? WHERE id=?",
                            (state, t, None if state == "unset" else t, link_id))
            if cur.rowcount == 0:
                raise NotFound("no such link")

    def unlink(self, link_id: str) -> None:
        with self.tx() as c:
            if c.execute("DELETE FROM identifier_links WHERE id=?", (link_id,)).rowcount == 0:
                raise NotFound("no such link")

    def links_for(self, identifier_id: str) -> list[Link]:
        with self.tx() as c:
            rows = c.execute("SELECT * FROM identifier_links WHERE a_id=? OR b_id=? ORDER BY created_at, id",
                             (identifier_id, identifier_id)).fetchall()
            return [self._link(c, r) for r in rows]

    def graph(self, profile_id: str) -> Graph:
        """The profile's identifiers as nodes, every link touching them, and the
        identifiers at the far end of a link that aren't on the profile yet. Links
        marked "no" are left out."""
        p = self.get_profile(profile_id)
        on = {pi.identifier.id for pi in p.identifiers}
        with self.tx() as c:
            rows = []
            if on:
                marks = ",".join("?" * len(on))
                rows = c.execute(
                    f"SELECT * FROM identifier_links WHERE confirm<>'no' AND (a_id IN ({marks}) OR b_id IN ({marks})) "
                    "ORDER BY created_at, id", (*on, *on)).fetchall()
            links = [self._link(c, r) for r in rows]
        outside: dict[str, Identifier] = {}
        for ln in links:
            for end in (ln.a, ln.b):
                if end.id not in on:
                    outside[end.id] = end
        return Graph(nodes=p.identifiers, links=links, outside=list(outside.values()))

    # ---- facts -------------------------------------------------------------------

    def add_fact(self, profile_id: str, attribute: str, value: str, source: Source | None = None,
                 confirm: str | None = None) -> str:
        """Add a fact (attribute: lower_snake_case, e.g. location, employer, breach).
        The same attribute and value again only adds the source. Returns the fact id."""
        if confirm is not None:
            _check_confirm(confirm)
        with self.tx() as c:
            self._require_profile(c, profile_id)
            fid = self._upsert_fact(c, profile_id, attribute, value, _merge_sources([], source), confirm)
            self._touch(c, profile_id)
        return fid

    def set_fact_confirm(self, fact_id: str, state: str) -> None:
        _check_confirm(state)
        t = now()
        with self.tx() as c:
            r = c.execute("SELECT profile_id FROM facts WHERE id=?", (fact_id,)).fetchone()
            if not r:
                raise NotFound("no such fact")
            c.execute("UPDATE facts SET confirm=?, updated_at=?, confirmed_at=? WHERE id=?",
                      (state, t, None if state == "unset" else t, fact_id))
            self._touch(c, r["profile_id"])

    def delete_fact(self, fact_id: str) -> None:
        with self.tx() as c:
            r = c.execute("SELECT profile_id FROM facts WHERE id=?", (fact_id,)).fetchone()
            if not r:
                raise NotFound("no such fact")
            c.execute("DELETE FROM facts WHERE id=?", (fact_id,))
            self._touch(c, r["profile_id"])
        self._checkpoint()

    # ---- internals ---------------------------------------------------------------

    def _require_profile(self, c: sqlite3.Connection, profile_id: str) -> sqlite3.Row:
        r = c.execute("SELECT * FROM profiles WHERE id=?", (profile_id,)).fetchone()
        if not r:
            raise NotFound("no such profile")
        return r

    def _touch(self, c: sqlite3.Connection, profile_id: str) -> None:
        c.execute("UPDATE profiles SET updated_at=? WHERE id=?", (now(), profile_id))

    def _drop_orphans(self, c: sqlite3.Connection, identifier_ids: list[str]) -> None:
        for iid in identifier_ids:
            if not c.execute("SELECT 1 FROM profile_identifiers WHERE identifier_id=?", (iid,)).fetchone():
                c.execute("DELETE FROM identifiers WHERE id=?", (iid,))  # links cascade

    def _upsert_identifier(self, c: sqlite3.Connection, kind: str, value: str) -> str:
        n = normalize_identifier(kind, value, self.default_region)
        idx = self._c.index("identifier", n.kind, n.canonical)
        r = c.execute("SELECT id FROM identifiers WHERE idx=?", (idx,)).fetchone()
        if r:
            return r["id"]
        iid = _new_id()
        c.execute("INSERT INTO identifiers(id, kind, idx, value, created_at) VALUES (?,?,?,?,?)",
                  (iid, n.kind, idx, self._c.encrypt(json.dumps({"display": n.display, "canonical": n.canonical}).encode(),
                                                      f"identifiers:value:{iid}"), now()))
        return iid

    def _upsert_pair(self, c: sqlite3.Connection, profile_id: str, identifier_id: str,
                     sources: list[Source], confirm: str | None) -> None:
        aad = f"profile_identifiers:sources:{profile_id}:{identifier_id}"
        t = now()
        r = c.execute("SELECT * FROM profile_identifiers WHERE profile_id=? AND identifier_id=?",
                      (profile_id, identifier_id)).fetchone()
        if r is None:
            state = confirm or "unset"
            c.execute("INSERT INTO profile_identifiers(profile_id, identifier_id, confirm, sources, created_at, "
                      "updated_at, confirmed_at) VALUES (?,?,?,?,?,?,?)",
                      (profile_id, identifier_id, state, self._enc_sources(sources[-MAX_SOURCES:], aad), t, t,
                       None if state == "unset" else t))
            return
        merged = self._dec_sources(r["sources"], aad)
        for s in sources:
            merged = _merge_sources(merged, s)
        state = _stronger(r["confirm"], confirm) if confirm else r["confirm"]
        c.execute("UPDATE profile_identifiers SET sources=?, confirm=?, updated_at=?, confirmed_at=? "
                  "WHERE profile_id=? AND identifier_id=?",
                  (self._enc_sources(merged, aad), state, t,
                   r["confirmed_at"] if state == r["confirm"] else (None if state == "unset" else t),
                   profile_id, identifier_id))

    def _upsert_fact(self, c: sqlite3.Connection, profile_id: str, attribute: str, value: str,
                     sources: list[Source], confirm: str | None) -> str:
        attribute = (attribute or "").strip().lower()
        if not ATTRIBUTE_RE.match(attribute):
            raise ValueError("fact attribute must be lower_snake_case, e.g. location")
        value = (value or "").strip()
        if not value or len(value) > MAX_FACT:
            raise ValueError(f"fact value must be 1 to {MAX_FACT} characters")
        idx = self._c.index("fact", *_fact_key(attribute, value))
        t = now()
        r = c.execute("SELECT * FROM facts WHERE profile_id=? AND idx=?", (profile_id, idx)).fetchone()
        if r is None:
            fid = _new_id()
            state = confirm or "unset"
            c.execute("INSERT INTO facts(id, profile_id, idx, body, sources, confirm, created_at, updated_at, "
                      "confirmed_at) VALUES (?,?,?,?,?,?,?,?,?)",
                      (fid, profile_id, idx,
                       self._c.encrypt(json.dumps({"attribute": attribute, "value": value}).encode(),
                                       f"facts:body:{fid}:{profile_id}"),
                       self._enc_sources(sources[-MAX_SOURCES:], f"facts:sources:{fid}:{profile_id}"),
                       state, t, t, None if state == "unset" else t))
            return fid
        fid = r["id"]
        saad = f"facts:sources:{fid}:{profile_id}"
        merged = self._dec_sources(r["sources"], saad)
        for s in sources:
            merged = _merge_sources(merged, s)
        state = _stronger(r["confirm"], confirm) if confirm else r["confirm"]
        c.execute("UPDATE facts SET sources=?, confirm=?, updated_at=?, confirmed_at=? WHERE id=?",
                  (self._enc_sources(merged, saad), state, t,
                   r["confirmed_at"] if state == r["confirm"] else (None if state == "unset" else t), fid))
        return fid

    def _identifier(self, r: sqlite3.Row) -> Identifier:
        v = json.loads(self._c.decrypt(r["value"], f"identifiers:value:{r['id']}"))
        return Identifier(id=r["id"], kind=r["kind"], value=v["display"])

    def _profile_identifier(self, r: sqlite3.Row) -> ProfileIdentifier:
        ident = Identifier(id=r["identifier_id"], kind=r["kind"], value=json.loads(
            self._c.decrypt(r["value"], f"identifiers:value:{r['identifier_id']}"))["display"])
        return ProfileIdentifier(
            identifier=ident, confirm=r["confirm"],
            sources=self._dec_sources(r["sources"],
                                      f"profile_identifiers:sources:{r['profile_id']}:{r['identifier_id']}"),
            created_at=r["created_at"], updated_at=r["updated_at"], confirmed_at=r["confirmed_at"])

    def _fact(self, r: sqlite3.Row) -> Fact:
        body = json.loads(self._c.decrypt(r["body"], f"facts:body:{r['id']}:{r['profile_id']}"))
        return Fact(id=r["id"], profile_id=r["profile_id"], attribute=body["attribute"], value=body["value"],
                    confirm=r["confirm"],
                    sources=self._dec_sources(r["sources"], f"facts:sources:{r['id']}:{r['profile_id']}"),
                    created_at=r["created_at"], updated_at=r["updated_at"], confirmed_at=r["confirmed_at"])

    def _link(self, c: sqlite3.Connection, r: sqlite3.Row) -> Link:
        a = self._identifier(c.execute("SELECT * FROM identifiers WHERE id=?", (r["a_id"],)).fetchone())
        b = self._identifier(c.execute("SELECT * FROM identifiers WHERE id=?", (r["b_id"],)).fetchone())
        return Link(id=r["id"], a=a, b=b, relation=r["relation"], confirm=r["confirm"],
                    sources=self._dec_sources(r["sources"], f"identifier_links:sources:{r['id']}:{r['a_id']}:{r['b_id']}"),
                    created_at=r["created_at"], updated_at=r["updated_at"], confirmed_at=r["confirmed_at"])

    def _summary(self, r: sqlite3.Row) -> ProfileSummary:
        return ProfileSummary(id=r["id"], label=self._dec_text(r["label"], f"profiles:label:{r['id']}"),
                              created_at=r["created_at"], updated_at=r["updated_at"],
                              identifier_count=r["n_ids"], fact_count=r["n_facts"])


_RANK = {"unset": 0, "maybe": 1, "no": 2, "yes": 3}
_CANDIDATE_ORDER = {"yes": 0, "maybe": 1, "unset": 2, "": 3, "no": 4}


def _stronger(a: str, b: str) -> str:
    return a if _RANK[a] >= _RANK[b] else b


def _fact_key(attribute: str, value: str) -> tuple[str, str]:
    return attribute, " ".join(value.split()).casefold()


def _clean_label(label: str) -> str:
    label = " ".join((label or "").split())
    if not label or len(label) > MAX_LABEL:
        raise ValueError(f"profile label must be 1 to {MAX_LABEL} characters")
    return label


def _clean_notes(notes: str) -> str:
    notes = notes or ""
    if len(notes) > MAX_NOTES:
        raise ValueError(f"notes are limited to {MAX_NOTES} characters")
    return notes


__all__ = [
    "CONFIRM_STATES", "Candidate", "Candidates", "Fact", "Graph", "Identifier", "Link", "NotFound", "Profile", "ProfileIdentifier",
    "ProfileMatch", "ProfileStore", "ProfileSummary", "Source",
]
