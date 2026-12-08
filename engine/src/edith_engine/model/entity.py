"""Entities: the nodes of the graph, and the rules that decide when two of them
are the same thing.

Identity is the whole ballgame in people-OSINT: the same human shows up as
`devtmack`, `@DevtMack`, `https://github.com/devtmack/`, `github:devtmack` and
`github.com/devtmack`. If those become four nodes the graph is useless; if
`john` and `John` on a case-sensitive platform become one node we invent a
person who does not exist.

So every entity has a *canonical value* produced by a per-kind function, and an
id derived only from (kind, canonical value). That makes ids deterministic:
re-running a source never duplicates a node, and merging is a set operation
rather than a guess.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

import phonenumbers
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .kinds import Kind


class InvalidEntity(ValueError):
    """The raw value cannot be a valid entity of that kind."""


# Query parameters that only track a click, never identify a page.
_TRACKING_PARAMS = frozenset(
    {
        "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
        "utm_id", "utm_name", "fbclid", "gclid", "dclid", "msclkid",
        "mc_cid", "mc_eid", "igshid", "ref_src", "ref_url", "s", "si",
    }
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s.]+$")
_URL_HOST_RE = re.compile(r"^(?:https?://)?(?:www\.)?([a-z0-9.\-]+\.[a-z]{2,})(/.*)?$", re.I)


def _text(raw: str) -> str:
    return unicodedata.normalize("NFKC", raw).strip()


def _username(raw: str) -> str:
    v = _text(raw)
    # Accept a profile URL as well as a bare handle; that is what gets pasted.
    m = _URL_HOST_RE.match(v)
    if m:
        rest = (m.group(2) or "").strip("/")
        v = rest.split("/")[0] if rest else ""
    v = v.lstrip("@").strip()
    if not v or len(v) > 64 or any(c in v for c in " /?#"):
        raise InvalidEntity(f"not a username: {raw!r}")
    return v.casefold()


def _email(raw: str) -> str:
    v = _text(raw)
    if v.lower().startswith("mailto:"):
        v = v[7:]
    v = v.casefold()
    if len(v) > 254 or not _EMAIL_RE.match(v):
        raise InvalidEntity(f"not an email address: {raw!r}")
    return v


def _phone(raw: str, *, region: str = "US") -> str:
    v = _text(raw)
    if v.lower().startswith("tel:"):
        v = v[4:]
    try:
        num = phonenumbers.parse(v, region)
    except phonenumbers.NumberParseException as e:
        raise InvalidEntity(f"not a phone number: {raw!r} ({e})") from None
    if not phonenumbers.is_valid_number(num):
        raise InvalidEntity(f"not a valid phone number: {raw!r}")
    return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)


def _name(raw: str) -> str:
    v = re.sub(r"\s+", " ", _text(raw))
    if not v or len(v) > 120 or not any(c.isalpha() for c in v):
        raise InvalidEntity(f"not a name: {raw!r}")
    return v.casefold()


def _url(raw: str) -> str:
    v = _text(raw)
    if not re.match(r"^[a-z][a-z0-9+.\-]*://", v, re.I):
        v = "https://" + v
    parts = urlsplit(v)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise InvalidEntity(f"not an http(s) URL: {raw!r}")
    host = parts.hostname or ""
    if not host:
        raise InvalidEntity(f"not a valid URL (no host): {raw!r}")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        # A hostname, checked in its punycode form so IDN domains still pass. This
        # rejects values that are not hosts at all, such as a phone number typed
        # into a "website" field.
        try:
            ascii_host = host.encode("idna").decode("ascii").casefold()
        except UnicodeError:
            raise InvalidEntity(f"not a valid URL host: {raw!r}") from None
        label = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
        if not re.fullmatch(rf"{label}(\.{label})+", ascii_host):
            raise InvalidEntity(f"not a valid URL host: {raw!r}") from None

    netloc = parts.netloc.casefold()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    query = [
        (k, val)
        for k, val in parse_qsl(parts.query, keep_blank_values=True)
        if k.casefold() not in _TRACKING_PARAMS
    ]
    path = parts.path or "/"
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    from urllib.parse import urlencode

    return urlunsplit((parts.scheme.lower(), netloc, path, urlencode(query), ""))


def _domain(raw: str) -> str:
    v = _text(raw).casefold()
    if "://" in v:
        v = urlsplit(v).netloc
    v = v.split("/")[0].split("@")[-1].split(":")[0]
    if v.startswith("www."):
        v = v[4:]
    if not v or "." not in v:
        raise InvalidEntity(f"not a domain: {raw!r}")
    try:
        return v.encode("idna").decode("ascii")
    except UnicodeError as e:
        raise InvalidEntity(f"not a domain: {raw!r}") from e


def _ip(raw: str) -> str:
    try:
        return str(ipaddress.ip_address(_text(raw)))
    except ValueError as e:
        raise InvalidEntity(f"not an IP address: {raw!r}") from e


def _account(raw: str) -> str:
    """`github.com:devtmack` — a profile on one platform."""
    v = _text(raw)
    if "://" in v or (_URL_HOST_RE.match(v) and ":" not in v):
        parts = urlsplit(v if "://" in v else f"https://{v}")
        host = parts.netloc.casefold().removeprefix("www.")
        handle = parts.path.strip("/").split("/")[0]
        if not host or not handle:
            raise InvalidEntity(f"not an account: {raw!r}")
        return f"{host}:{handle.casefold()}"
    site, sep, handle = v.partition(":")
    if not sep:
        raise InvalidEntity(f"not an account (want 'site:handle'): {raw!r}")
    return f"{_domain(site)}:{_username(handle)}"


def _avatar(raw: str) -> str:
    v = _text(raw)
    if v.casefold().startswith("sha256:"):
        digest = v.split(":", 1)[1].strip().casefold()
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise InvalidEntity(f"not a sha256 digest: {raw!r}")
        return f"sha256:{digest}"
    return _url(v)


def _breach(raw: str) -> str:
    v = re.sub(r"[^a-z0-9]+", "-", _text(raw).casefold()).strip("-")
    if not v or len(v) > 120:
        raise InvalidEntity(f"not a breach name: {raw!r}")
    return v


def _location(raw: str) -> str:
    v = re.sub(r"\s+", " ", _text(raw)).casefold()
    v = re.sub(r",\s*", ", ", v).strip(" ,")
    if not v or len(v) > 200:
        raise InvalidEntity(f"not a location: {raw!r}")
    return v


def _organization(raw: str) -> str:
    v = re.sub(r"\s+", " ", _text(raw)).casefold()
    if not v or len(v) > 200:
        raise InvalidEntity(f"not an organization: {raw!r}")
    return v


def _pgp_key(raw: str) -> str:
    v = _text(raw).casefold().removeprefix("0x")
    v = re.sub(r"[^0-9a-f]", "", v)
    if not 16 <= len(v) <= 64:
        raise InvalidEntity(f"not a PGP fingerprint: {raw!r}")
    return v.upper()


def _person(raw: str) -> str:
    """A resolved human. `raw` may be `kind:value` of its first anchor."""
    v = _text(raw)
    if not v:
        raise InvalidEntity("person needs an anchor")
    kind, sep, value = v.partition(":")
    if sep and kind in {k.value for k in Kind}:
        return f"{kind}:{canonicalize(Kind(kind), value)}"
    return re.sub(r"\s+", " ", v).casefold()


_CANONICALIZERS = {
    Kind.USERNAME: _username,
    Kind.EMAIL: _email,
    Kind.PHONE: _phone,
    Kind.NAME: _name,
    Kind.URL: _url,
    Kind.DOCUMENT: _url,
    Kind.DOMAIN: _domain,
    Kind.IP: _ip,
    Kind.ACCOUNT: _account,
    Kind.AVATAR: _avatar,
    Kind.BREACH: _breach,
    Kind.LOCATION: _location,
    Kind.ORGANIZATION: _organization,
    Kind.PGP_KEY: _pgp_key,
    Kind.PERSON: _person,
}


def canonicalize(kind: Kind, raw: str, *, region: str = "US") -> str:
    """The one true form of a raw value for a kind. Raises InvalidEntity."""
    fn = _CANONICALIZERS.get(Kind(kind))
    if fn is None:  # pragma: no cover - all kinds are mapped
        raise InvalidEntity(f"unknown kind {kind!r}")
    if Kind(kind) is Kind.PHONE:
        return fn(raw, region=region)
    return fn(raw)


def entity_id(kind: Kind, value: str) -> str:
    """Deterministic id: (kind, canonical value) -> id. Same input, same node."""
    digest = hashlib.sha256(f"{Kind(kind).value}\x00{value}".encode()).hexdigest()[:16]
    return f"{Kind(kind).value}_{digest}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Entity(BaseModel):
    """A node. Construct with the raw value; it is canonicalized on the way in."""

    model_config = ConfigDict(extra="forbid")

    id: str = ""
    kind: Kind
    value: str
    display: str = ""
    attrs: dict[str, Any] = Field(default_factory=dict)
    first_seen: datetime = Field(default_factory=_now)
    last_seen: datetime = Field(default_factory=_now)

    @model_validator(mode="before")
    @classmethod
    def _canonicalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        kind = Kind(data["kind"])
        raw = data.get("raw") or data.get("value") or ""
        region = str(data.pop("region", "US"))
        canonical = canonicalize(kind, raw, region=region)
        data["kind"] = kind
        data["value"] = canonical
        if not data.get("display"):
            data["display"] = raw
        if not data.get("id"):
            data["id"] = entity_id(kind, canonical)
        return data

    @property
    def key(self) -> tuple[str, str]:
        return (self.kind.value, self.value)

    def __str__(self) -> str:
        return self.display or self.value
