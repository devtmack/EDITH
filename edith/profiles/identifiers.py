"""Identifier kinds the profile store links, and how each is normalised.

Every identifier has two forms:
- `display`: what EDITH shows (case kept where it carries meaning, e.g. a name).
- `canonical`: what equality is judged on (case folded, IPs compressed, phones in
  E.164). The blind index is built from this, so "JohnDoe" and "johndoe" are one node.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from ..inputs import EMAIL_RE, NAME_RE, USERNAME_RE, InvalidQuery

KINDS = {
    "username": "Username",
    "email": "Email",
    "phone": "Phone number",
    "ip": "IP address",
    "name": "Name",
    "account": "Account",  # a handle on a named platform, e.g. instagram:johndoe123
    "url": "Profile link",
}

PLATFORM_RE = re.compile(r"^[a-z0-9][a-z0-9.\-_]{0,62}$")


@dataclass(frozen=True)
class Normalized:
    kind: str
    display: str
    canonical: str


def account_value(platform: str, handle: str) -> str:
    return f"{platform}:{handle}"


def normalize_identifier(kind: str, value: str, default_region: str = "US") -> Normalized:
    """Validate and normalise. Raises InvalidQuery with a readable message."""
    if kind not in KINDS:
        raise InvalidQuery(f"Unknown identifier type: {kind}")
    v = (value or "").strip()
    if not v:
        raise InvalidQuery("Empty identifier.")

    if kind == "email":
        v = v.lower()
        if not EMAIL_RE.match(v):
            raise InvalidQuery("That doesn't look like an email address.")
        return Normalized(kind, v, v)

    if kind == "username":
        v = v.lstrip("@")
        if not USERNAME_RE.match(v):
            raise InvalidQuery("Usernames are 1 to 64 characters with no spaces or URL symbols.")
        return Normalized(kind, v, v.casefold())

    if kind == "phone":
        from ..inputs import normalize_phone

        e164 = normalize_phone(v, default_region)
        return Normalized(kind, e164, e164)

    if kind == "ip":
        try:
            ip = ipaddress.ip_address(v.strip("[]"))
        except ValueError:
            raise InvalidQuery("That isn't an IPv4 or IPv6 address.") from None
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        s = str(ip)
        return Normalized(kind, s, s)

    if kind == "name":
        v = " ".join(v.split())
        if not (2 <= len(v) <= 80 and NAME_RE.match(v)):
            raise InvalidQuery("Names are letters, spaces, hyphens and apostrophes, up to 80 characters.")
        return Normalized(kind, v, v.casefold())

    if kind == "account":
        platform, sep, handle = v.partition(":")
        platform = platform.strip().lower().removeprefix("www.")
        handle = handle.strip().lstrip("@")
        if not sep or not PLATFORM_RE.match(platform):
            raise InvalidQuery("Accounts are written platform:handle, e.g. instagram:johndoe123.")
        if not USERNAME_RE.match(handle):
            raise InvalidQuery("Account handles are 1 to 64 characters with no spaces or URL symbols.")
        return Normalized(kind, account_value(platform, handle), account_value(platform, handle.casefold()))

    # url
    if len(v) > 2048:
        raise InvalidQuery("That link is too long.")
    parts = urlsplit(v)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise InvalidQuery("Links must start with http:// or https://.")
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    canonical = host + path + (("?" + parts.query) if parts.query else "")
    return Normalized(kind, v, canonical)
