"""Turning a pasted string into a seed entity.

Shared by the CLI and the API so "what did the user mean" is answered once.
Validation runs through `canonicalize` first because pydantic re-wraps a model
validator's ValueError, which would hide InvalidEntity behind a ValidationError.
"""

from __future__ import annotations

from .model import Entity, InvalidEntity, Kind, canonicalize

# Order matters: an email can look like a username, a phone can look like neither.
_ORDER = (Kind.EMAIL, Kind.PHONE, Kind.USERNAME)


def detect(raw: str, *, kind: str | None = None, region: str = "US") -> Entity:
    if kind and kind != "auto":
        return Entity(kind=Kind(kind), value=raw, region=region)
    for candidate in _ORDER:
        try:
            canonicalize(candidate, raw, region=region)
        except InvalidEntity:
            continue
        return Entity(kind=candidate, value=raw, region=region)
    return Entity(kind=Kind.NAME, value=raw)
