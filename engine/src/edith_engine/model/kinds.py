"""The entity kinds EDITH understands.

A kind is the *type of a node on the graph*. Kinds are deliberately small in
number: every new kind costs canonicalization rules, planner rules and UI
rendering. Add one only when the entity is genuinely a different thing (a
different primary key and a different graph role), not when it is a field of
an existing thing.

`seed_kinds` are the four things a human can type into the search box.
"""

from __future__ import annotations

from enum import StrEnum


class Kind(StrEnum):
    # --- seeds: what a human types -------------------------------------------
    USERNAME = "username"
    EMAIL = "email"
    PHONE = "phone"
    NAME = "name"

    # --- people --------------------------------------------------------------
    PERSON = "person"  # the resolved human all the other nodes hang off

    # --- identifiers ---------------------------------------------------------
    ACCOUNT = "account"  # a profile on one platform: site + handle
    AVATAR = "avatar"  # a picture URL, and the hash that lets us link copies
    URL = "url"
    DOMAIN = "domain"
    IP = "ip"
    PGP_KEY = "pgp_key"
    BREACH = "breach"  # breach metadata only, never contents
    DOCUMENT = "document"  # a page/file that mentions someone

    # --- facts ---------------------------------------------------------------
    ORGANIZATION = "organization"
    LOCATION = "location"
    ADDRESS = "address"


SEED_KINDS: frozenset[Kind] = frozenset({Kind.USERNAME, Kind.EMAIL, Kind.PHONE, Kind.NAME})

# Kinds whose canonical value is a plain string a human can re-search.
SEARCHABLE_KINDS: frozenset[Kind] = SEED_KINDS

# Kinds that identify a *person-ish* subject, i.e. can be the left side of a
# "this is the same human" claim.
SUBJECT_KINDS: frozenset[Kind] = frozenset(
    {Kind.PERSON, Kind.USERNAME, Kind.EMAIL, Kind.PHONE, Kind.ACCOUNT}
)
