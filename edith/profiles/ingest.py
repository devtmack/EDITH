"""Save what a case found into a person's profile, and read back what's known.

Everything saved this way starts with confirm state "unset": a search result is a
lead until you mark it. Anything already marked on the profile keeps its mark, so a
"no" stays a "no" when the same thing turns up again.

Search links and username guesses (leads) are not saved. Photo geolocation results
are not saved here either.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..correlate import BREACH_MODULES, build_profile, case_tree
from ..db import Database
from ..inputs import InvalidQuery
from .store import Candidates, ProfileMatch, ProfileStore, Source

CASE_KINDS = ("username", "email", "phone", "name")


@dataclass
class IngestReport:
    identifiers: int = 0
    facts: int = 0
    links: int = 0
    skipped: list[str] = field(default_factory=list)  # values that didn't validate, by kind only


def profiles_for_case(store: ProfileStore, db: Database, case_id: int) -> list[ProfileMatch]:
    """Saved profiles that already hold this case's search term."""
    case = db.get_case(case_id)
    if not case or case["kind"] not in CASE_KINDS:
        return []
    try:
        return store.find_profiles(case["kind"], case["query"])
    except InvalidQuery:
        return []


def candidates_for_case(store: ProfileStore, db: Database, case_id: int) -> Candidates:
    """Which saved people this case could be about: the search term, weighed with the
    linked cases' search terms and the usernames, emails and names its findings report."""
    case = db.get_case(case_id)
    if not case or case["kind"] not in CASE_KINDS:
        return Candidates()
    found = build_profile(db, case_id)
    context = [(c["kind"], c["query"]) for c in found.cases if c["kind"] in CASE_KINDS]
    for key, kind in (("usernames", "username"), ("emails", "email"), ("names", "name")):
        context += [(kind, v) for v, _n in found.identifiers.get(key, [])]
    try:
        return store.candidates(case["kind"], case["query"], context)
    except InvalidQuery:
        return Candidates()


def ingest_case(store: ProfileStore, db: Database, case_id: int, profile_id: str,
                include_linked: bool = True) -> IngestReport:
    """Add the case's search term and what its findings report to the profile.
    With include_linked, linked (pivot) cases come along too."""
    report = IngestReport()
    cases = case_tree(db, case_id) if include_linked else [c for c in [db.get_case(case_id)] if c]
    for case in cases:
        if case["kind"] not in CASE_KINDS:
            continue
        try:
            root = store.add_identifier(profile_id, case["kind"], case["query"],
                                        Source(module="search", case_id=case["id"]))
            report.identifiers += 1
        except InvalidQuery:
            report.skipped.append(case["kind"])
            continue
        for f in db.findings_for(case["id"]):
            data = f["data"]
            if data.get("lead") or str(data.get("kind", "")).startswith("geo_"):
                continue
            src = Source(module=f["module"], site=f["site"], url=f["url"], confidence=f["confidence"],
                         case_id=case["id"], finding_id=f["id"])
            if f["module"] in BREACH_MODULES:
                store.add_fact(profile_id, "breach", str(data.get("breach") or f["site"]), src)
                report.facts += 1
                continue

            domain = str(data.get("domain") or "").lower().removeprefix("www.")
            if domain and case["kind"] == "username":
                # an account with this handle exists on this site
                acc = _add(store, report, profile_id, "account", f"{domain}:{case['query']}", src)
                if acc:
                    store.link_identifiers(root, acc, "same_handle", src)
                    report.links += 1
            elif domain and case["kind"] in ("email", "phone"):
                store.add_fact(profile_id, f"registered_with_{case['kind']}", domain, src)
                report.facts += 1

            for key, kind in (("usernames", "username"), ("emails", "email"), ("names", "name"), ("links", "url")):
                for v in data.get(key) or []:
                    iid = _add(store, report, profile_id, kind, str(v), src)
                    if iid and iid != root:
                        store.link_identifiers(root, iid, "seen_with", src)
                        report.links += 1
            for loc in data.get("locations") or []:
                loc = str(loc).strip()
                if loc:
                    store.add_fact(profile_id, "location", loc, src)
                    report.facts += 1
    return report


def _add(store: ProfileStore, report: IngestReport, profile_id: str, kind: str, value: str,
         src: Source) -> str | None:
    try:
        iid = store.add_identifier(profile_id, kind, value, src)
    except InvalidQuery:
        report.skipped.append(kind)
        return None
    report.identifiers += 1
    return iid
