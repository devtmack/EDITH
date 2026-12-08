"""Public PGP keys for an email, from keyservers and Proton (free, no key).

A key lists the names and email addresses its owner attached to it (often
other addresses of the same person) and the date it was made.

- keys.openpgp.org only shows an address after its owner confirmed it by email:
  high.
- Proton's key server answers for Proton mailboxes (including custom domains on
  Proton). A key there means the mailbox exists, and its date is about when the
  mailbox was made: high.
- keyserver.ubuntu.com takes any key anyone uploads, with any address on it:
  medium.

All three are asked with the HKP "machine readable index" request.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import quote, unquote

import httpx

from . import Finding, Module, ModuleResult

SERVERS = (
    # (label, lookup URL, page to open, confidence, what the key date means)
    ("keys.openpgp.org", "https://keys.openpgp.org/pks/lookup",
     "https://keys.openpgp.org/search?q={}", "high", "PGP key created"),
    ("Proton", "https://api.protonmail.ch/pks/lookup", "", "high", "Proton mailbox key created"),
    ("keyserver.ubuntu.com", "https://keyserver.ubuntu.com/pks/lookup",
     "https://keyserver.ubuntu.com/pks/lookup?search={}&op=index", "medium", "PGP key created (unverified keyserver)"),
)
_UID = re.compile(r"^\s*(?P<name>[^<(]*?)\s*(?:\((?P<comment>[^)]*)\))?\s*(?:<(?P<email>[^>]+)>)?\s*$")
EMAIL = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")


def _day(ts: str) -> str | None:
    if not ts or not ts.isdigit():
        return None
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return None


def parse_index(text: str) -> list[dict]:
    """Keys in an HKP machine-readable index: [{"fingerprint", "created", "expires", "uids": [...]}]."""
    keys: list[dict] = []
    for line in text.splitlines():
        parts = line.strip().split(":")
        if parts[0] == "pub" and len(parts) >= 5:
            keys.append({"fingerprint": parts[1], "algo": parts[2], "bits": parts[3],
                         "created": _day(parts[4]), "expires": _day(parts[5]) if len(parts) > 5 else None,
                         "revoked": "r" in (parts[6] if len(parts) > 6 else ""), "uids": []})
        elif parts[0] == "uid" and len(parts) >= 2 and keys:
            keys[-1]["uids"].append(unquote(parts[1]))
    return keys


def split_uid(uid: str) -> tuple[str, str]:
    """("Jane Doe", "jane@example.com") from "Jane Doe (work) <jane@example.com>"; either may be empty."""
    uid = uid.strip()
    if EMAIL.match(uid):
        return "", uid
    m = _UID.match(uid)
    if not m:
        return uid, ""
    name, email = (m.group("name") or "").strip(), (m.group("email") or "").strip()
    if EMAIL.match(name) and not email:  # "jane@example.com" written without brackets
        return "", name
    if EMAIL.match(name) and email and not EMAIL.match(email):  # "<Jane Doe>" swapped, as some tools write
        name, email = email, name
    return name, email


def finding_for(label: str, page: str, confidence: str, what: str, keys: list[dict], email: str) -> Finding | None:
    keys = [k for k in keys if any(email.lower() in u.lower() for u in k["uids"]) or not k["uids"]]
    if not keys:
        return None
    names, emails, events = [], [], []
    for k in keys:
        for u in k["uids"]:
            n, e = split_uid(u)
            if n and not EMAIL.match(n):
                names.append(n)
            if e:
                emails.append(e)
        if k["created"]:
            events.append({"date": k["created"], "what": what})
    names = list(dict.fromkeys(names))
    emails = list(dict.fromkeys(emails))
    others = [e for e in emails if e.lower() != email.lower()]
    first = min((k["created"] for k in keys if k["created"]), default="")
    summary = " · ".join(x for x in (
        f"{len(keys)} key{'s' if len(keys) != 1 else ''}",
        ", ".join(names[:2]),
        f"also lists {', '.join(others[:3])}" if others else "",
        f"oldest {first}" if first else "",
    ) if x)
    return Finding(
        site=f"PGP keys: {label}",
        url=page.format(quote(email)) if page else "",
        confidence=confidence,
        summary=summary,
        data={
            "domain": "proton.me" if label == "Proton" else label,
            "names": names,
            "emails": emails,
            "events": list({(e["date"], e["what"]): e for e in events}.values()),
            "keys": [{k2: v for k2, v in k.items() if k2 != "algo"} for k in keys],
        },
    )


class PgpModule(Module):
    name = "pgp"
    label = "PGP keys and Proton mailbox"
    kinds = ("email",)
    description = "Public PGP keys for this email: names and other addresses on them, and when they were made."

    def run(self, query: str, settings, client: httpx.Client | None = None) -> ModuleResult:
        own = client is None
        client = client or httpx.Client(timeout=15, proxy=settings.proxy)
        findings, failed = [], []
        try:
            for label, url, page, confidence, what in SERVERS:
                try:
                    r = client.get(url, params={"op": "index", "options": "mr", "search": query},
                                   headers={"User-Agent": "EDITH-OSINT"})
                except httpx.HTTPError:
                    failed.append(label)
                    continue
                if r.status_code == 404:  # HKP's "no keys"
                    continue
                if r.status_code != 200:
                    failed.append(label)
                    continue
                f = finding_for(label, page, confidence, what, parse_index(r.text), query)
                if f:
                    findings.append(f)
        finally:
            if own:
                client.close()
        if failed and len(failed) == len(SERVERS):
            raise RuntimeError("No key server answered")
        msg = (f"Keys on {', '.join(f.site.removeprefix('PGP keys: ') for f in findings)}"
               if findings else "No public PGP keys for this email")
        if failed:
            msg += f"; {', '.join(failed)} didn't answer"
        return ModuleResult(findings=findings, stats={"servers_with_keys": len(findings), "failed": len(failed)},
                            message=msg)
