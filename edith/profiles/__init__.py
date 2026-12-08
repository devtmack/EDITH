"""Saved people for EDITH: encrypted per-person profiles and the links between a
person's identifiers. See store.py for the data model and security notes."""

from __future__ import annotations

from .card import Card, Field, normalize_place, resolve_card
from .config import ProfileSettings
from .crypto import DecryptError, ProfileKeyError, generate_key
from .store import (
    CONFIRM_STATES,
    Fact,
    Graph,
    Identifier,
    Link,
    NotFound,
    Profile,
    ProfileIdentifier,
    ProfileMatch,
    ProfileStore,
    ProfileSummary,
    Source,
)


def open_store(settings: ProfileSettings | None = None) -> ProfileStore:
    """Open the store from settings. Raises ProfileKeyError if no key is set or the key
    doesn't match the store."""
    s = settings or ProfileSettings.from_env()
    return ProfileStore(s.db_path, s.master_key(), default_region=s.default_region)


__all__ = [
    "Card", "CONFIRM_STATES", "DecryptError", "Fact", "Field", "Graph", "Identifier", "Link", "normalize_place",
    "NotFound", "Profile", "resolve_card",
    "ProfileIdentifier", "ProfileKeyError", "ProfileMatch", "ProfileSettings", "ProfileStore",
    "ProfileSummary", "Source", "generate_key", "open_store",
]
