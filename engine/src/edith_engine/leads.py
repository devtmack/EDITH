"""Turning a name into plausible handles to try.

A name is the weakest seed: it identifies a person, not an account. Guessing handles is
useful — it gives the analyst somewhere to click — but it is **not evidence**, so these
never become claims. They are suggestions attached to a run, and the UI offers them as
one-click searches. Nothing enters the graph until a search finds something.
"""

from __future__ import annotations

import re

_TRIM = re.compile(r"[^a-z0-9 ]+")


def _parts(full_name: str) -> tuple[str, str]:
    cleaned = _TRIM.sub(" ", full_name.casefold())
    tokens = [t for t in cleaned.split() if len(t) > 1]
    if not tokens:
        return "", ""
    if len(tokens) == 1:
        return tokens[0], ""
    return tokens[0], tokens[-1]


def username_candidates(full_name: str, limit: int = 8) -> list[str]:
    """The usual handle shapes, most likely first. Order is stable and deduped."""
    first, last = _parts(full_name)
    if not first:
        return []
    if not last:
        return [first][:limit]

    shapes = [
        f"{first}{last}",
        f"{first}.{last}",
        f"{first}_{last}",
        f"{first}-{last}",
        f"{first[0]}{last}",
        f"{first}{last[0]}",
        f"{last}{first}",
        f"{last}.{first}",
    ]
    out: list[str] = []
    for shape in shapes:
        value = shape.lower()
        if len(value) >= 3 and value not in out:
            out.append(value)
    return out[:limit]
