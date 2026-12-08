"""PGP keyservers: public keys published for an email address.

A key carries the user IDs its owner attached ("Jane Doe <jane@example.com>"),
which often name the person and list their *other* addresses. How much the
key says about the address depends on the server that hands it back, so each
server is its own `Source`, with its own basis, rate limit and failure:

* keys.openpgp.org only lists an address after its owner clicked a
  verification mail, so a key there is `platform_observed`.
* Proton's key server answers for Proton mailboxes (custom domains included);
  a key there means Proton itself holds that mailbox: `platform_observed`.
* keyserver.ubuntu.com takes any key anyone uploads with any address on it,
  so a key there is `third_party_index`.

All three are asked with the HKP machine-readable index
(`op=index&options=mr`). "No keys" arrives three ways and all mean the same:
404 (keys.openpgp.org, Ubuntu), `info:1:0` with no `pub` lines (Proton), or an
empty body. Anything else unreadable is "couldn't check", never "not found".

Claims, from the email address the run asked about:

* email `PUBLISHED_KEY` -> the key (`Kind.PGP_KEY`, by fingerprint), at the
  server's basis, `Match.EXACT` (the server matched the exact address).
* key `HAS_NAME` -> each name in a user ID. The key owner typed it, so it is
  `self_published` on the servers that verify; on Ubuntu it stays third-party.
* key `HAS_EMAIL` -> each *other* address in a user ID, at the server's basis.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import unquote, urlencode

import httpx

from ..model import Basis, Entity, Kind, Match, Predicate
from ..net import TooLarge
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult

_UID = re.compile(r"^\s*(?P<name>[^<(]*?)\s*(?:\((?P<comment>[^)]*)\))?\s*(?:<(?P<email>[^>]+)>)?\s*$")
_EMAIL = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")
_HKP_HEADERS = {"accept": "text/plain"}


def _day(raw: str) -> str | None:
    if not raw or not raw.isdigit():
        return None
    try:
        return datetime.fromtimestamp(int(raw), tz=timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return None


def parse_index(text: str) -> list[dict] | None:
    """Keys in an HKP machine-readable index, or None if this is not one.

    Each key: {"fingerprint", "algo", "bits", "created", "expires", "revoked", "uids"}.
    """
    keys: list[dict] = []
    recognised = False
    for line in text.splitlines():
        parts = line.strip().split(":")
        tag = parts[0]
        if tag == "info":
            recognised = True
        elif tag == "pub" and len(parts) >= 5:
            recognised = True
            flags = parts[6] if len(parts) > 6 else ""
            keys.append(
                {
                    "fingerprint": parts[1],
                    "algo": parts[2],
                    "bits": parts[3],
                    "created": _day(parts[4]),
                    "expires": _day(parts[5]) if len(parts) > 5 else None,
                    "revoked": "r" in flags,
                    "uids": [],
                }
            )
        elif tag == "uid" and len(parts) >= 2 and keys:
            keys[-1]["uids"].append(unquote(parts[1]))
    if not recognised and text.strip():
        return None
    return keys


def split_uid(uid: str) -> tuple[str, str]:
    """("Jane Doe", "jane@example.com") from "Jane Doe (work) <jane@example.com>"; either may be empty."""
    uid = uid.strip()
    if _EMAIL.match(uid):
        return "", uid
    m = _UID.match(uid)
    if not m:
        return uid, ""
    name, email = (m.group("name") or "").strip(), (m.group("email") or "").strip()
    if _EMAIL.match(name) and not email:  # "jane@example.com" written without brackets
        return "", name
    if _EMAIL.match(name) and email and not _EMAIL.match(email):  # "jane@example.com <Jane Doe>"
        name, email = email, name
    return name, email


def _lists(key: dict, address: str) -> bool:
    """The key really is for this address (Ubuntu's search also matches substrings)."""
    if not key["uids"]:
        return True  # the server matched on the address and returned no UIDs to check
    wanted = address.casefold()
    return any(split_uid(u)[1].casefold() == wanted for u in key["uids"])


class _Keyserver(Source):
    """Shared skeleton: one HKP index request, one claim per key."""

    lookup: str = ""
    page: str = ""  # a human-readable page for the address, if the server has one
    name_basis: Basis = Basis.SELF

    def _page_for(self, address: str) -> str:
        return self.page.format(q=urlencode({"q": address})[2:]) if self.page else ""

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        address = subject.value
        url = f"{self.lookup}?{urlencode({'op': 'index', 'options': 'mr', 'search': address})}"
        try:
            response = await ctx.fetch(url, headers=_HKP_HEADERS)
        except (httpx.HTTPError, TooLarge) as exc:
            return ctx.result(complete=False, stats={"found": False, "reason": type(exc).__name__})

        if response.status_code == 404:  # HKP's "no keys for that"
            return ctx.result(stats={"found": False, "status": 404})
        if response.status_code != 200:
            return ctx.result(complete=False, stats={"found": False, "status": response.status_code})

        keys = parse_index(response.text)
        if keys is None:
            return ctx.result(complete=False, stats={"found": False, "reason": "unexpected payload"})

        basis = self.meta.basis or Basis.THIRD_PARTY
        source_url = self._page_for(address) or url
        kept = 0
        for key in keys:
            if not _lists(key, address):
                continue
            try:
                node = ctx.entity(
                    Kind.PGP_KEY,
                    key["fingerprint"],
                    server=self.meta.name,
                    algo=key["algo"],
                    bits=key["bits"],
                    created=key["created"],
                    expires=key["expires"],
                    revoked=key["revoked"],
                )
            except ValueError:  # a short key id or garbage instead of a fingerprint
                continue
            kept += 1
            ctx.claim(subject, Predicate.PUBLISHED_KEY, node, basis=basis, match=Match.EXACT,
                      url=source_url, raw=" | ".join(key["uids"]))
            for uid in key["uids"]:
                name, email = split_uid(uid)
                if name and not _EMAIL.match(name):
                    try:
                        ctx.claim(node, Predicate.HAS_NAME, ctx.entity(Kind.NAME, name),
                                  basis=self.name_basis, url=source_url, raw=uid)
                    except ValueError:
                        pass
                if email and email.casefold() != address.casefold():
                    try:
                        other = ctx.entity(Kind.EMAIL, email)
                    except ValueError:
                        continue
                    ctx.claim(node, Predicate.HAS_EMAIL, other, basis=basis, match=Match.EXACT,
                              url=source_url, raw=uid)

        return ctx.result(stats={"found": kept > 0, "keys": kept})


class OpenPgpKeysSource(_Keyserver):
    """[keys.openpgp.org] Keys whose owner verified this address."""

    lookup = "https://keys.openpgp.org/pks/lookup"
    page = "https://keys.openpgp.org/search?q={q}"
    name_basis = Basis.SELF
    meta = SourceMeta(
        name="pgp_openpgp",
        label="PGP keys (keys.openpgp.org)",
        accepts=frozenset({Kind.EMAIL}),
        produces=frozenset({Kind.PGP_KEY, Kind.NAME, Kind.EMAIL}),
        basis=Basis.PLATFORM,
        cost=Cost.FREE,
        rate=RateLimit(per_minute=30, concurrency=1),
        citation="https://keys.openpgp.org/about/api",
    )


class ProtonKeysSource(_Keyserver):
    """[Proton] The key Proton holds for a Proton mailbox."""

    lookup = "https://api.protonmail.ch/pks/lookup"
    name_basis = Basis.SELF
    meta = SourceMeta(
        name="pgp_proton",
        label="PGP keys (Proton)",
        accepts=frozenset({Kind.EMAIL}),
        produces=frozenset({Kind.PGP_KEY, Kind.NAME, Kind.EMAIL}),
        basis=Basis.PLATFORM,
        cost=Cost.FREE,
        rate=RateLimit(per_minute=30, concurrency=1),
        citation="https://proton.me/support/pgp-key-management",
    )


class UbuntuKeysSource(_Keyserver):
    """[keyserver.ubuntu.com] Keys anyone uploaded with this address on them."""

    lookup = "https://keyserver.ubuntu.com/pks/lookup"
    page = "https://keyserver.ubuntu.com/pks/lookup?op=index&search={q}"
    name_basis = Basis.THIRD_PARTY
    meta = SourceMeta(
        name="pgp_ubuntu",
        label="PGP keys (keyserver.ubuntu.com)",
        accepts=frozenset({Kind.EMAIL}),
        produces=frozenset({Kind.PGP_KEY, Kind.NAME, Kind.EMAIL}),
        basis=Basis.THIRD_PARTY,
        cost=Cost.FREE,
        rate=RateLimit(per_minute=30, concurrency=1),
        citation="https://keyserver.ubuntu.com",
    )


PGP_SOURCES = (OpenPgpKeysSource, ProtonKeysSource, UbuntuKeysSource)
