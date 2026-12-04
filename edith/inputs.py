"""What kind of identifier a query is, and whether it is well formed."""

from __future__ import annotations

import re

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
# Characters that break profile URLs; Maigret skips these too.
USERNAME_RE = re.compile(r"^[^\s/\\?#&%<>\"'`]{1,64}$")

PHONE_RE = re.compile(r"^\+?[\d\s().\-]{7,22}$")
NAME_RE = re.compile(r"^[^\W\d_][^\W\d_ .'\-]*(?:[ .'\-]+[^\W\d_][^\W\d_ .'\-]*)*\.?$")

KINDS = {
    "username": "Username",
    "email": "Email",
    "phone": "Phone number",
    "name": "Full name",
    "image": "Photo",
}
TEXT_KINDS = ("username", "email", "phone", "name")


class InvalidQuery(ValueError):
    pass


def detect_kind(query: str) -> str:
    q = query.strip()
    if EMAIL_RE.match(q):
        return "email"
    if PHONE_RE.match(q) and 7 <= sum(ch.isdigit() for ch in q) <= 15:
        return "phone"
    if " " in q and NAME_RE.match(q):
        return "name"
    return "username"


def normalize_phone(query: str, default_region: str = "US") -> str:
    """Return the number in E.164 form (+17575550100)."""
    import phonenumbers

    try:
        n = phonenumbers.parse(query, None if query.strip().startswith("+") else default_region)
    except phonenumbers.NumberParseException:
        raise InvalidQuery("That doesn't look like a phone number.") from None
    if not phonenumbers.is_possible_number(n):
        raise InvalidQuery("That number has the wrong length for its country.")
    return phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164)


def normalize(kind: str, query: str, default_region: str = "US") -> str:
    q = query.strip()
    if kind == "email":
        q = q.lower()
        if not EMAIL_RE.match(q):
            raise InvalidQuery("That doesn't look like an email address.")
        return q
    if kind == "username":
        q = q.lstrip("@")
        if not USERNAME_RE.match(q):
            raise InvalidQuery("Usernames are 1 to 64 characters with no spaces or URL symbols.")
        return q
    if kind == "phone":
        return normalize_phone(q, default_region)
    if kind == "name":
        q = " ".join(q.split())
        if not (2 <= len(q) <= 80 and NAME_RE.match(q)):
            raise InvalidQuery("Names are letters, spaces, hyphens and apostrophes, up to 80 characters.")
        return q
    raise InvalidQuery(f"Unknown search type: {kind}")
