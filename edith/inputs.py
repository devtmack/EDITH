"""What kind of identifier a query is, and whether it is well formed."""

from __future__ import annotations

import re

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
# Characters that break profile URLs; Maigret skips these too.
USERNAME_RE = re.compile(r"^[^\s/\\?#&%<>\"'`]{1,64}$")

KINDS = {
    "username": "Username",
    "email": "Email",
    "image": "Photo",
}
TEXT_KINDS = ("username", "email")


class InvalidQuery(ValueError):
    pass


def detect_kind(query: str) -> str:
    q = query.strip()
    if EMAIL_RE.match(q):
        return "email"
    return "username"


def normalize(kind: str, query: str) -> str:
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
    raise InvalidQuery(f"Unknown search type: {kind}")
