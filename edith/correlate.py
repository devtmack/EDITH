"""Cross-check findings across modules and linked cases.

- Collects names, usernames, emails, links and locations seen anywhere in a case
  and its linked (pivot) cases, with how many independent sources reported each.
- Marks a site "corroborated" when two different modules (for example Maigret on
  a username and holehe on a linked email) both found an account on it, and
  raises that hit's confidence one level.
- Marks a breach "confirmed" when two breach sources (XposedOrNot and paid
  HIBP) both list the email in it, and raises its confidence one level.
- Suggests pivots: identifiers not searched yet.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import urlparse

from .db import Database
from .inputs import EMAIL_RE, NAME_RE, USERNAME_RE

_UP = {"low": "medium", "medium": "high", "high": "high"}
BREACH_MODULES = {"hibp", "xposedornot"}


def _breach_key(f: dict) -> str:
    return re.sub(r"[^a-z0-9]", "", str(f["data"].get("breach") or f["site"]).lower())


def case_tree(db: Database, case_id: int) -> list[dict]:
    """The case, its ancestors' root, and every linked case under that root."""
    case = db.get_case(case_id)
    if not case:
        return []
    root = case
    seen = {root["id"]}
    while root.get("parent_id") and root["parent_id"] not in seen:
        parent = db.get_case(root["parent_id"])
        if not parent:
            break
        seen.add(parent["id"])
        root = parent
    out, stack = [], [root]
    visited: set[int] = set()
    while stack:
        c = stack.pop()
        if c["id"] in visited:
            continue
        visited.add(c["id"])
        out.append(c)
        stack.extend(reversed(db.child_cases(c["id"])))
    return out


def _domain(f: dict) -> str:
    d = (f["data"].get("domain") or "").lower().removeprefix("www.")
    if not d and f.get("url"):
        d = urlparse(f["url"]).netloc.lower().removeprefix("www.")
    return d


@dataclass
class Profile:
    cases: list[dict] = field(default_factory=list)
    identifiers: dict[str, list[tuple[str, int]]] = field(default_factory=dict)
    corroborated: dict[str, list[str]] = field(default_factory=dict)
    corroborated_breaches: dict[str, list[str]] = field(default_factory=dict)
    pivots: list[tuple[str, str]] = field(default_factory=list)


def build_profile(db: Database, case_id: int) -> Profile:
    cases = case_tree(db, case_id)
    searched = {(c["kind"], c["query"].lower()) for c in cases}
    sources: dict[str, dict[str, set]] = {
        k: defaultdict(set) for k in ("names", "usernames", "emails", "links", "locations")
    }
    domain_sources: dict[str, set] = defaultdict(set)
    candidates: list[tuple[str, str]] = []
    breach_sources: dict[str, set] = defaultdict(set)

    for c in cases:
        for f in db.findings_for(c["id"]):
            if f["data"].get("lead"):  # search links and ideas are not evidence
                candidates.extend((k, v) for k, v in f["data"].get("candidates") or [])
                continue
            src = (f["module"], c["id"])
            if f["module"] in BREACH_MODULES:
                breach_sources[_breach_key(f)].add(f["module"])
            else:  # a breach is not an account
                d = _domain(f)
                if d:
                    domain_sources[d].add(src)
            for key in sources:
                for v in f["data"].get(key) or []:
                    v = str(v).strip()
                    if v:
                        sources[key][v].add((f["module"], f["site"]))

    identifiers = {
        k: sorted(((v, len(s)) for v, s in vals.items()), key=lambda x: (-x[1], x[0].lower()))
        for k, vals in sources.items()
        if vals
    }
    corroborated = {
        d: sorted({m for m, _ in s})
        for d, s in domain_sources.items()
        if len({m for m, _ in s}) >= 2
    }

    corroborated_breaches = {b: sorted(m) for b, m in breach_sources.items() if len(m) >= 2}

    pivots: list[tuple[str, str]] = []
    for v, _n in identifiers.get("usernames", []):
        if USERNAME_RE.match(v) and ("username", v.lower()) not in searched:
            pivots.append(("username", v))
    for v, _n in identifiers.get("emails", []):
        if EMAIL_RE.match(v) and ("email", v.lower()) not in searched:
            pivots.append(("email", v))
    for v, _n in identifiers.get("names", []):
        if " " in v.strip() and NAME_RE.match(v) and ("name", v.lower()) not in searched:
            pivots.append(("name", v))
    for c in cases:  # an email's local part is often reused as a username
        if c["kind"] == "email":
            local = c["query"].split("@", 1)[0]
            if USERNAME_RE.match(local) and ("username", local.lower()) not in searched:
                if ("username", local) not in pivots:
                    pivots.append(("username", local))
    for k, v in candidates:
        if (k, v.lower()) not in searched and (k, v) not in pivots:
            pivots.append((k, v))
    return Profile(
        cases=cases,
        identifiers=identifiers,
        corroborated=corroborated,
        corroborated_breaches=corroborated_breaches,
        pivots=pivots[:24],
    )


def effective_confidence(finding: dict, profile: Profile) -> tuple[str, bool]:
    """(confidence after cross-checking, whether it was corroborated)."""
    if finding["data"].get("lead"):
        return finding["confidence"], False
    if finding["module"] in BREACH_MODULES:
        if _breach_key(finding) in profile.corroborated_breaches:
            return _UP[finding["confidence"]], True
        return finding["confidence"], False
    d = _domain(finding)
    if d in profile.corroborated:
        return _UP[finding["confidence"]], True
    return finding["confidence"], False
