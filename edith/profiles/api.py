"""JSON routes for saved people.

Every route sits behind the same three locks as the rest of the engine (Cloudflare
Access, EDITH's login, and a CSRF token on anything that changes data), so these
handlers never see an unauthenticated request. They are thin: validate, call the
store, return JSON. The store does the encryption and the blind indexes; nothing
here logs a person's values.

Route order matters: FastAPI matches in declaration order and a profile id is a
plain string, so the static paths (`/match`, `/candidates`, `/merge`, `/links/...`) are declared
before `/{profile_id}`.

With no key the store is off, `get_store` answers 503 and the site says why.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Callable, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..inputs import InvalidQuery
from .card import resolve_card
from .crypto import DecryptError, ProfileKeyError
from .store import (
    CONFIRM_STATES,
    Candidate,
    Candidates,
    Fact,
    Link,
    NotFound,
    Profile,
    ProfileIdentifier,
    ProfileMatch,
    ProfileStore,
    ProfileSummary,
)

router = APIRouter(prefix="/api/profiles", tags=["profiles"])

T = TypeVar("T")


def get_store(request: Request) -> ProfileStore:
    """The open store, or 503 with the reason it is off."""
    store = getattr(request.app.state, "profiles", None)
    if store is None:
        raise HTTPException(503, getattr(request.app.state, "profiles_off", "Saved profiles are off"))
    return store


def run_guarded(fn: Callable[[], T]) -> T:
    """Translate store errors into HTTP ones. Never echoes a stored value back."""
    try:
        return fn()
    except NotFound as e:
        raise HTTPException(404, str(e)) from None
    except (InvalidQuery, ValueError) as e:
        raise HTTPException(400, str(e)) from None
    except DecryptError:
        raise HTTPException(
            500,
            "A saved value failed its integrity check. The store may be damaged or was written with another key.",
        ) from None
    except ProfileKeyError as e:
        raise HTTPException(503, str(e)) from None


# ---- request bodies ---------------------------------------------------------------


class NewProfile(BaseModel):
    label: str = ""
    notes: str = ""


class EditProfile(BaseModel):
    label: str | None = None
    notes: str | None = None


class NewIdentifier(BaseModel):
    kind: str = ""
    value: str = ""


class NewFact(BaseModel):
    attribute: str = ""
    value: str = ""


class NewLink(BaseModel):
    a: str = ""
    b: str = ""
    relation: str = "seen_with"


class Mark(BaseModel):
    state: str = ""


class Merge(BaseModel):
    keep: str = ""
    drop: str = ""


# ---- serialising ------------------------------------------------------------------


def _sources(item: ProfileIdentifier | Fact | Link) -> list[dict[str, Any]]:
    return [asdict(s) for s in item.sources]


def _identifier(pi: ProfileIdentifier) -> dict[str, Any]:
    return {
        "id": pi.identifier.id,
        "kind": pi.identifier.kind,
        "value": pi.identifier.value,
        "confirm": pi.confirm,
        "sources": _sources(pi),
        "created_at": pi.created_at,
        "updated_at": pi.updated_at,
        "confirmed_at": pi.confirmed_at,
        "shared_with": list(pi.shared_with),
    }


def _fact(f: Fact) -> dict[str, Any]:
    return {
        "id": f.id,
        "attribute": f.attribute,
        "value": f.value,
        "confirm": f.confirm,
        "sources": _sources(f),
        "created_at": f.created_at,
        "updated_at": f.updated_at,
        "confirmed_at": f.confirmed_at,
    }


def _link(ln: Link) -> dict[str, Any]:
    return {
        "id": ln.id,
        "a": {"id": ln.a.id, "kind": ln.a.kind, "value": ln.a.value},
        "b": {"id": ln.b.id, "kind": ln.b.kind, "value": ln.b.value},
        "relation": ln.relation,
        "confirm": ln.confirm,
        "sources": _sources(ln),
        "created_at": ln.created_at,
        "updated_at": ln.updated_at,
        "confirmed_at": ln.confirmed_at,
    }


def _summary(s: ProfileSummary) -> dict[str, Any]:
    return {
        "id": s.id,
        "label": s.label,
        "created_at": s.created_at,
        "updated_at": s.updated_at,
        "identifiers": s.identifier_count,
        "facts": s.fact_count,
    }


def _profile(p: Profile) -> dict[str, Any]:
    return {
        "id": p.id,
        "label": p.label,
        "notes": p.notes,
        "created_at": p.created_at,
        "updated_at": p.updated_at,
        "identifiers": [_identifier(pi) for pi in p.identifiers],
        "facts": [_fact(f) for f in p.facts],
    }


# ---- people -----------------------------------------------------------------------


@router.get("/match")
def match(
    kind: str,
    value: str,
    store: ProfileStore = Depends(get_store),
) -> dict[str, Any]:
    """Saved profiles that already hold this identifier. What a new search reads back."""
    found: list[ProfileMatch] = run_guarded(lambda: store.find_profiles(kind, value))
    return {"profiles": [{"id": m.profile.id, "label": m.profile.label, "confirm": m.confirm} for m in found]}


@router.get("/candidates")
def candidates(
    kind: str,
    value: str,
    store: ProfileStore = Depends(get_store),
) -> dict[str, Any]:
    """Which saved people this identifier could belong to, narrowed by your marks:
    confirmed (marked yes), possible (best first) and ruled out (marked no)."""
    return candidates_json(run_guarded(lambda: store.candidates(kind, value)))


def candidates_json(found: Candidates) -> dict[str, Any]:
    def one(c: Candidate) -> dict[str, Any]:
        return {"id": c.profile.id, "label": c.profile.label, "confirm": c.confirm, "shared": c.shared,
                "shared_yes": c.shared_yes, "against": c.against, "sources": c.sources}

    return {"confirmed": [one(c) for c in found.confirmed], "possible": [one(c) for c in found.possible],
            "ruled_out": [one(c) for c in found.ruled_out]}


@router.post("/merge")
def merge(body: Merge, store: ProfileStore = Depends(get_store)) -> dict[str, Any]:
    run_guarded(lambda: store.merge_profiles(body.keep, body.drop))
    return {"ok": True, "profile_id": body.keep}


@router.get("")
def list_people(store: ProfileStore = Depends(get_store)) -> dict[str, Any]:
    """Summaries, plus the card's pin and picture so the list shows a face and a place.
    A profile that can't be decrypted is still listed, without them."""
    out = []
    for summary in run_guarded(store.list_profiles):
        item = _summary(summary)
        try:
            card = resolve_card(store.get_profile(summary.id))
            item["pin"] = card.pin.value
            item["picture"] = card.picture.value
        except DecryptError:
            item["pin"] = item["picture"] = ""
        out.append(item)
    return {"profiles": out, "states": list(CONFIRM_STATES)}


@router.post("")
def create_person(body: NewProfile, store: ProfileStore = Depends(get_store)) -> dict[str, Any]:
    pid = run_guarded(lambda: store.create_profile(body.label, body.notes))
    return {"profile_id": pid}


@router.get("/{profile_id}")
def get_person(profile_id: str, store: ProfileStore = Depends(get_store)) -> dict[str, Any]:
    profile = run_guarded(lambda: store.get_profile(profile_id))
    graph = run_guarded(lambda: store.graph(profile_id))
    return {
        "profile": _profile(profile),
        "card": resolve_card(profile).as_dict(),
        "links": [_link(ln) for ln in graph.links],
        "outside": [{"id": o.id, "kind": o.kind, "value": o.value} for o in graph.outside],
    }


@router.post("/{profile_id}")
def edit_person(profile_id: str, body: EditProfile, store: ProfileStore = Depends(get_store)) -> dict[str, Any]:
    run_guarded(lambda: store.update_profile(profile_id, label=body.label, notes=body.notes))
    return {"ok": True}


@router.post("/{profile_id}/delete")
def delete_person(profile_id: str, store: ProfileStore = Depends(get_store)) -> dict[str, Any]:
    run_guarded(lambda: store.delete_profile(profile_id))
    return {"ok": True}


# ---- identifiers on a person ------------------------------------------------------


@router.post("/{profile_id}/identifiers")
def add_identifier(profile_id: str, body: NewIdentifier, store: ProfileStore = Depends(get_store)) -> dict[str, Any]:
    iid = run_guarded(lambda: store.add_identifier(profile_id, body.kind, body.value))
    return {"identifier_id": iid}


@router.post("/{profile_id}/identifiers/{identifier_id}/confirm")
def mark_identifier(
    profile_id: str, identifier_id: str, body: Mark, store: ProfileStore = Depends(get_store)
) -> dict[str, Any]:
    run_guarded(lambda: store.set_identifier_confirm(profile_id, identifier_id, body.state))
    return {"ok": True}


@router.post("/{profile_id}/identifiers/{identifier_id}/remove")
def remove_identifier(profile_id: str, identifier_id: str, store: ProfileStore = Depends(get_store)) -> dict[str, Any]:
    """Take it off the profile. To keep it and say "not this person", mark it "no"."""
    run_guarded(lambda: store.remove_identifier(profile_id, identifier_id))
    return {"ok": True}


# ---- facts ------------------------------------------------------------------------


@router.post("/{profile_id}/facts")
def add_fact(profile_id: str, body: NewFact, store: ProfileStore = Depends(get_store)) -> dict[str, Any]:
    fid = run_guarded(lambda: store.add_fact(profile_id, body.attribute, body.value))
    return {"fact_id": fid}


@router.post("/{profile_id}/facts/{fact_id}/confirm")
def mark_fact(profile_id: str, fact_id: str, body: Mark, store: ProfileStore = Depends(get_store)) -> dict[str, Any]:
    run_guarded(lambda: store.set_fact_confirm(fact_id, body.state))
    return {"ok": True}


@router.post("/{profile_id}/facts/{fact_id}/delete")
def delete_fact(profile_id: str, fact_id: str, store: ProfileStore = Depends(get_store)) -> dict[str, Any]:
    run_guarded(lambda: store.delete_fact(fact_id))
    return {"ok": True}


# ---- links between identifiers ----------------------------------------------------


@router.post("/{profile_id}/links")
def link_identifiers(profile_id: str, body: NewLink, store: ProfileStore = Depends(get_store)) -> dict[str, Any]:
    lid = run_guarded(lambda: store.link_identifiers(body.a, body.b, body.relation))
    return {"link_id": lid}


@router.post("/links/{link_id}/confirm")
def mark_link(link_id: str, body: Mark, store: ProfileStore = Depends(get_store)) -> dict[str, Any]:
    run_guarded(lambda: store.set_link_confirm(link_id, body.state))
    return {"ok": True}


@router.post("/links/{link_id}/delete")
def delete_link(link_id: str, store: ProfileStore = Depends(get_store)) -> dict[str, Any]:
    run_guarded(lambda: store.unlink(link_id))
    return {"ok": True}
