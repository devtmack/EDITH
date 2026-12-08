"""Resolve a saved person into the card EDITH shows: a name, a picture, the primary
IP, a home address, the most frequent address, and — when those aren't known — the
smallest place the evidence can defend.

Pure functions: no network, no database. `resolve_card()` takes exactly what
`ProfileStore` holds, so it is testable with plain objects and can't leak.

Two rules the owner asked for:
- Every field says where it came from and whether it is confirmed (you marked it
  yes), derived (the engine worked it out) or guessed (a last resort). Derived is
  never shown as fact.
- The pin falls back to the smallest place name that is true, "Richmond, VA", and
  never to a street that wasn't actually reported. A street address is only used
  when a source (or you) gave one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .store import Fact, Profile, ProfileIdentifier

CONFIRMED, DERIVED, GUESSED, UNKNOWN = "confirmed", "derived", "guessed", "unknown"
CONFIRM_ORDER = {"yes": 0, "maybe": 1, "unset": 2, "no": 3}

US_STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "florida": "FL", "georgia": "GA",
    "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA",
    "kansas": "KS", "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV", "new hampshire": "NH",
    "new jersey": "NJ", "new mexico": "NM", "new york": "NY", "north carolina": "NC",
    "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA",
    "rhode island": "RI", "south carolina": "SC", "south dakota": "SD", "tennessee": "TN",
    "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY", "district of columbia": "DC",
}
COUNTRIES = {
    "usa", "u.s.a.", "u.s.", "us", "united states", "united states of america", "america",
    "uk", "u.k.", "united kingdom", "england", "scotland", "wales", "ireland", "canada",
    "australia", "new zealand", "germany", "france", "spain", "italy", "netherlands",
    "belgium", "sweden", "norway", "denmark", "finland", "poland", "portugal", "brazil",
    "mexico", "india", "japan", "china", "south korea", "singapore", "south africa",
}


@dataclass(frozen=True)
class Field:
    """One slot on the card, with the provenance to back it up."""

    value: str = ""
    state: str = UNKNOWN
    sources: tuple[str, ...] = ()
    why: str = ""

    def as_dict(self) -> dict:
        return {"value": self.value, "state": self.state, "sources": list(self.sources), "why": self.why}


@dataclass(frozen=True)
class Card:
    name: Field = field(default_factory=Field)
    picture: Field = field(default_factory=Field)
    primary_ip: Field = field(default_factory=Field)
    home_address: Field = field(default_factory=Field)
    frequent_address: Field = field(default_factory=Field)
    pin: Field = field(default_factory=Field)

    def as_dict(self) -> dict:
        return {
            "name": self.name.as_dict(),
            "picture": self.picture.as_dict(),
            "primary_ip": self.primary_ip.as_dict(),
            "home_address": self.home_address.as_dict(),
            "frequent_address": self.frequent_address.as_dict(),
            "pin": self.pin.as_dict(),
        }

    @property
    def anchors(self) -> int:
        """How many of the five anchor fields are actually known."""
        return sum(1 for f in (self.name, self.picture, self.primary_ip, self.home_address) if f.value)


# ---- picking a value --------------------------------------------------------------


def _source_names(sources) -> tuple[str, ...]:
    out: list[str] = []
    for s in sources:
        tag = (getattr(s, "site", "") or getattr(s, "module", "") or "").strip()
        if tag and tag not in out:
            out.append(tag)
    return tuple(out)


def _best_identifier(profile: Profile, kind: str) -> ProfileIdentifier | None:
    """Yes first, then the most independently reported. A "no" is never used."""
    candidates = [pi for pi in profile.identifiers if pi.identifier.kind == kind and pi.confirm != "no"]
    if not candidates:
        return None
    return min(candidates, key=lambda pi: (CONFIRM_ORDER.get(pi.confirm, 2), -len(pi.sources), pi.created_at))


def _best_fact(profile: Profile, attribute: str) -> Fact | None:
    facts = [f for f in profile.facts if f.attribute == attribute and f.confirm != "no"]
    if not facts:
        return None
    return min(facts, key=lambda f: (CONFIRM_ORDER.get(f.confirm, 2), -len(f.sources), f.created_at))


def _field_from(item, value: str, what: str) -> Field:
    state = CONFIRMED if item.confirm == "yes" else DERIVED
    sources = _source_names(item.sources)
    if state == CONFIRMED:
        why = f"you marked this {what} as confirmed"
    elif sources:
        why = f"reported by {', '.join(sources[:3])}"
    else:
        why = f"worked out from the case, not confirmed"
    return Field(value=value, state=state, sources=sources, why=why)


# ---- the card ---------------------------------------------------------------------


def resolve_card(profile: Profile) -> Card:
    name = _name(profile)
    picture = _picture(profile)
    primary_ip = _primary_ip(profile)
    home = _home_address(profile)
    frequent = _frequent_address(profile)
    return Card(
        name=name, picture=picture, primary_ip=primary_ip, home_address=home,
        frequent_address=frequent, pin=_pin(home, frequent, profile),
    )


def _name(profile: Profile) -> Field:
    """A name you confirmed wins; then the name you gave the profile; then the best
    name a source reported; then something worked out from a handle."""
    pick = _best_identifier(profile, "name")
    if pick and pick.confirm == "yes":
        return _field_from(pick, pick.identifier.value, "name")
    label = (profile.label or "").strip()
    if label:
        return Field(label, CONFIRMED, (), "the name you gave this person")
    if pick:
        return _field_from(pick, pick.identifier.value, "name")
    for kind in ("username", "email"):
        pick = _best_identifier(profile, kind)
        if pick:
            value = pick.identifier.value.split("@", 1)[0]
            return Field(value, GUESSED, _source_names(pick.sources), f"worked out from a {kind}")
    return Field(why="no name has been reported")


def _picture(profile: Profile) -> Field:
    pick = _best_fact(profile, "picture") or _best_fact(profile, "avatar")
    if not pick:
        return Field(why="no source has published a picture")
    return _field_from(pick, pick.value, "picture")


def _primary_ip(profile: Profile) -> Field:
    pick = _best_identifier(profile, "ip")
    if not pick:
        return Field(why="no IP has been reported or added")
    field_ = _field_from(pick, pick.identifier.value, "IP")
    if len(pick.shared_with) > 1:
        field_ = Field(field_.value, field_.state, field_.sources,
                       field_.why + f"; also on {len(pick.shared_with) - 1} other profile(s)")
    return field_


def _home_address(profile: Profile) -> Field:
    pick = _best_fact(profile, "address")
    if not pick:
        return Field(why="no source has published a street address")
    return _field_from(pick, pick.value, "address")


def _frequent_address(profile: Profile) -> Field:
    """The location the most independent sources agree on, normalised so
    'Richmond, Virginia' and 'Richmond, VA' count as the same place."""
    groups: dict[str, list[Fact]] = {}
    for fact in profile.facts:
        if fact.attribute not in ("location", "address") or fact.confirm == "no" or not fact.value.strip():
            continue
        groups.setdefault(normalize_place(fact.value), []).append(fact)
    groups.pop("", None)
    if not groups:
        return Field(why="no location has been reported")
    place, facts = max(
        groups.items(),
        key=lambda kv: (len({s.site or s.module for f in kv[1] for s in f.sources}), len(kv[1]), len(kv[0].split(","))),
    )
    sources: list[str] = []
    for f in facts:
        for s in _source_names(f.sources):
            if s not in sources:
                sources.append(s)
    state = CONFIRMED if any(f.confirm == "yes" for f in facts) else DERIVED
    why = (f"confirmed by you" if state == CONFIRMED else f"seen in {len(facts)} report(s)")
    return Field(place, state, tuple(sources), why)


def _pin(home: Field, frequent: Field, profile: Profile) -> Field:
    """The smallest place the evidence defends. An address only when one was given."""
    if home.value:
        return Field(normalize_place(home.value), home.state, home.sources, home.why)
    if frequent.value:
        return Field(frequent.value, frequent.state, frequent.sources, frequent.why)
    return Field(why="nothing on this profile is tied to a place yet")


# ---- place names ------------------------------------------------------------------


def _clean(part: str) -> str:
    cleaned = " ".join(str(part or "").split())
    if cleaned[:1].isdigit():
        return ""  # a house-number line: "123 Main St" is a street, not a place name
    # A ZIP or postcode glued to the region: "VA 23220" -> "VA"
    words = [w for w in cleaned.split(" ") if not any(ch.isdigit() for ch in w)]
    return " ".join(words) if words else ""


def normalize_place(text: str) -> str:
    """'Richmond, Virginia, United States' -> 'Richmond, VA'. Never invents a street:
    a leading address line (anything with digits) is dropped, so the result is the
    city/region a source actually named."""
    parts = [p for p in (_clean(p) for p in str(text or "").split(",")) if p]
    if not parts:
        return ""
    while len(parts) > 1 and parts[-1].casefold() in COUNTRIES:
        parts.pop()
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    region = US_STATES.get(parts[-1].casefold(), parts[-1])
    city = next((p for p in parts[:-1] if not any(ch.isdigit() for ch in p)), parts[0])
    return f"{city}, {region}" if region else city


__all__ = ["Card", "Field", "normalize_place", "resolve_card"]
