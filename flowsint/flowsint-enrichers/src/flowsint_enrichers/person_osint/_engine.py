"""Shared body of the EDITH engine enrichers: call the engine, write what it found.

The engine does the lookups, identity, confidence and recursion. This file only
turns one run's `entities` and `edges` into Flowsint nodes and relationships:

- Each engine entity becomes a typed node whose nodeKey is a stable key built from
  the engine's canonical `value` (so re-running never duplicates a node) and whose
  label and human fields use the engine's `display` ("Linux Foundation", not
  "linux foundation").
- The entity that matches the searched value is the node you launched from; edges
  attach to it rather than to a copy.
- Each entity link becomes a relationship typed `<PREDICATE>__<source>`, e.g.
  HAS_ACCOUNT__github_username, so the source is visible on the canvas.
- A literal fact (an edge with `value`) becomes a property on its subject.
- The best-scored edge into a node sets its confidence, label, source and URL and
  is its `primary_claim_id`, the one claim a mark on the canvas is sent to; every
  claim id is kept in `source_claim_ids` for provenance. An account with a HAS_NAME
  link gets that name as its display name. The owner's yes / no / maybe
  (`review_state`) is only written when the engine has one, so a mark made on the
  canvas is not cleared by re-running.
- `incomplete` sources ("couldn't check", e.g. a 429) are logged as such, never as
  "not found".
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from flowsint_core.core import logger as _logger
from flowsint_core.core.enricher_base import Enricher
from flowsint_types import (
    PersonAccount,
    PersonBreach,
    PersonEmail,
    PersonLocation,
    PersonOrganization,
    PersonPerson,
    PersonPhone,
    Username,
    Website,
)

from . import _client

REVIEW_STATES = {"yes", "no", "maybe"}
MAX_DEPTH = 3


def rel_label(predicate: str, source: str) -> str:
    p = (
        re.sub(r"[^A-Z0-9_]", "_", str(predicate or "related_to").upper()).strip("_")
        or "RELATED_TO"
    )
    s = re.sub(r"[^a-z0-9_]", "_", str(source or "").lower()).strip("_")
    return f"{p}__{s}" if s else p


def _scalar_attrs(attrs: Any) -> Dict[str, Any]:
    """Entity attrs that can live on a Neo4j node as they are."""
    out: Dict[str, Any] = {}
    if not isinstance(attrs, dict):
        return out
    for k, v in attrs.items():
        key = re.sub(r"[^a-zA-Z0-9_]", "_", str(k))[:60]
        if isinstance(v, (str, int, float, bool)) and key:
            out[key] = v
        elif isinstance(v, list) and all(
            isinstance(x, (str, int, float, bool)) for x in v
        ):
            out[key] = v[:50]
    return out


def _split_account(value: str) -> Tuple[str, str]:
    platform, sep, handle = str(value).partition(":")
    return (platform, handle) if sep else ("unknown", platform)


def build_entity(ent: dict, extra: Dict[str, Any]) -> Optional[Any]:
    """One engine entity as a Flowsint object, or None for a kind with no node."""
    kind = str(ent.get("kind") or "")
    value = str(ent.get("value") or "")
    display = str(ent.get("display") or value)
    base = {**_scalar_attrs(ent.get("attrs")), **extra, "engine_id": ent.get("id")}
    if kind == "account":
        platform, handle = _split_account(value)
        return PersonAccount(
            platform=platform,
            username=handle,
            display_name=base.pop("display_name", None),
            **base,
        )
    if kind == "email":
        return PersonEmail(email=value, **base)
    if kind == "phone":
        return PersonPhone(number=value, **base)
    if kind == "name":
        return PersonPerson(person_id=str(ent.get("id")), full_name=display, **base)
    if kind == "person":  # e.g. made by POST /api/merge
        return PersonPerson(person_id=str(ent.get("id")), full_name=display, **base)
    # value is the engine's canonical key (lowercased, slugged); display keeps the
    # casing people expect. The node key is still normalised from it.
    if kind == "location":
        return PersonLocation(place=display, **base)
    if kind == "organization":
        return PersonOrganization(name=display, **base)
    if kind == "breach":
        return PersonBreach(name=display, **base)
    if kind == "username":
        return Username(value=value, **base)
    if kind == "url" and value.startswith(("http://", "https://")):
        return Website(url=value, **base)
    return None  # avatar and unknown kinds: properties, not nodes


def _matches(ent: dict, seed_kind: str, seed_value: str) -> bool:
    if ent.get("kind") != seed_kind:
        return False
    v = str(ent.get("value") or "").strip().lower()
    s = seed_value.strip().lower()
    if v == s or v.lstrip("@") == s.lstrip("@"):
        return True
    if seed_kind == "phone":  # "+1 (415) 555-0100" and "+14155550100" are one number
        digits = re.sub(r"[^0-9+]", "", s)
        if digits:
            return re.sub(r"[^0-9+]", "", v) == digits
    return False


def plan(
    run: dict, seed_kind: str, seed_value: str
) -> Tuple[
    Optional[str],
    Dict[str, Dict[str, Any]],
    List[Tuple[str, str, str]],
    Dict[str, Dict[str, Any]],
]:
    """Work out, without touching the graph, what one engine run adds.

    Returns (seed entity id, {entity id: provenance props}, [(subject id, object id,
    relationship label)], {entity id: literal facts and avatars as props}).
    """
    entities = {e["id"]: e for e in run.get("entities") or [] if e.get("id")}
    seed_id = next(
        (i for i, e in entities.items() if _matches(e, seed_kind, seed_value)), None
    )
    prov: Dict[str, Dict[str, Any]] = {}
    facts: Dict[str, Dict[str, Any]] = {}
    links: List[Tuple[str, str, str]] = []
    for edge in run.get("edges") or []:
        subj, obj = edge.get("subject"), edge.get("object")
        if obj:
            if subj not in entities and subj != seed_id:
                continue
            target = entities.get(obj) or {}
            if target.get("kind") == "avatar":  # a picture is a property of its subject
                facts.setdefault(subj, {})["profile_picture_url"] = target.get("value")
                continue
            links.append(
                (
                    subj,
                    obj,
                    rel_label(edge.get("predicate", ""), edge.get("source", "")),
                )
            )
            p = prov.setdefault(obj, {"source_claim_ids": []})
            if edge.get("id"):
                p["source_claim_ids"].append(str(edge["id"]))
            score = edge.get("score")
            if isinstance(score, (int, float)) and score >= p.get("confidence", -1):
                if edge.get("id"):
                    p["primary_claim_id"] = str(edge["id"])
                p.update(
                    confidence=float(score),
                    confidence_label=edge.get("label"),
                    source_module=edge.get("source"),
                    source_url=edge.get("url"),
                    source_query=seed_value,
                )
                if edge.get("observed_at"):
                    p["observed_at"] = edge["observed_at"]
            if edge.get("status") in REVIEW_STATES:
                p["review_state"] = edge["status"]
        elif edge.get("value") is not None and subj:
            key = re.sub(
                r"[^a-z0-9_]", "_", str(edge.get("predicate") or "fact").lower()
            )[:60]
            if key in ("has_avatar", "avatar"):
                key = "profile_picture_url"
            facts.setdefault(subj, {})[key] = edge["value"]
    # An account's name lives in its own node; copy it onto the account so the
    # canvas shows "Linus Torvalds", not a bare handle. The key stays platform:handle.
    for subj, obj, label in links:
        a, b = entities.get(subj) or {}, entities.get(obj) or {}
        pair = None
        if label.startswith("HAS_NAME") and a.get("kind") == "account":
            pair = (subj, b)
        elif label.startswith("HAS_ACCOUNT") and b.get("kind") == "account":
            if a.get("kind") in ("name", "person"):
                pair = (obj, a)
        if pair and pair[1].get("kind") in ("name", "person"):
            name = str(pair[1].get("display") or pair[1].get("value") or "").strip()
            if name:
                facts.setdefault(pair[0], {}).setdefault("display_name", name)
    return seed_id, prov, links, facts


class EdithEngineEnricher(Enricher):
    """Base for edith_username / edith_email / edith_phone / edith_name."""

    seed_kind = ""  # engine kind
    seed_field = ""  # field on the input type holding the value
    category_name = ""  # the neighbouring upstream enrichers' category

    def __init__(self, sketch_id=None, scan_id=None, vault=None, params=None, **kwargs):
        super().__init__(
            sketch_id=sketch_id,
            scan_id=scan_id,
            params_schema=self.get_params_schema(),
            vault=vault,
            params=params,
            **kwargs,
        )
        self._writes: List[Tuple[Any, dict]] = []

    @classmethod
    def category(cls) -> str:
        return cls.category_name or cls.InputType.__name__

    @classmethod
    def key(cls) -> str:
        return cls.seed_field

    @classmethod
    def get_params_schema(cls) -> List[Dict[str, Any]]:
        return [
            {
                "name": "depth",
                "type": "select",
                "description": "Hops for the engine to follow from this node (it stops at its budget).",
                "required": False,
                "default": "1",
                "options": [
                    {"label": "1 (seconds)", "value": "1"},
                    {"label": "2", "value": "2"},
                    {"label": "3", "value": "3"},
                ],
            }
        ]

    def _depth(self) -> int:
        try:
            return max(1, min(MAX_DEPTH, int(str(self.params.get("depth") or "1"))))
        except ValueError:
            return 1

    def _seed_value(self, item: Any) -> str:
        v = getattr(item, self.seed_field, None)
        if v is None and isinstance(item, dict):
            v = item.get(self.seed_field)
        return str(v or "").strip()

    async def scan(self, data: List[Any]) -> List[Any]:
        self._writes = []
        out: List[Any] = []
        for item in data:
            query = self._seed_value(item)
            if not query:
                continue
            try:
                run = await _client.run(query, self.seed_kind, depth=self._depth())
            except Exception as exc:
                # The engine failed or is unreachable: this is "couldn't check", not "nothing found".
                _logger.Logger.error(
                    self.sketch_id,
                    {
                        "message": f"EDITH engine couldn't run {self.seed_kind} {query}: {type(exc).__name__}: {exc}"
                    },
                )
                continue
            for src in run.get("incomplete") or []:
                _logger.Logger.warn(
                    self.sketch_id,
                    {"message": f"Couldn't check (not the same as not found): {src}"},
                )
            for err in run.get("errors") or []:
                _logger.Logger.error(
                    self.sketch_id, {"message": f"Engine error: {err}"}
                )
            self._writes.append((item, run))
            out.extend(
                e
                for e in run.get("entities") or []
                if not _matches(e, self.seed_kind, query)
            )
        return out

    def postprocess(
        self, results: List[Any], input_data: Optional[List[Any]] = None
    ) -> List[Any]:
        if not self._graph_service:
            return results
        for item, run in self._writes:
            query = self._seed_value(item)
            seed_id, prov, links, facts = plan(run, self.seed_kind, query)
            objs: Dict[str, Any] = {}
            if seed_id:
                objs[seed_id] = item
                if facts.get(
                    seed_id
                ):  # facts about the searched value land on its node
                    self.create_node(
                        type(item)(
                            **{**item.model_dump(exclude_unset=True), **facts[seed_id]}
                        )
                    )
            for ent in run.get("entities") or []:
                eid = ent.get("id")
                if not eid or eid in objs:
                    continue
                props = {**prov.get(eid, {}), **facts.get(eid, {})}
                if not props.get("source_claim_ids"):
                    props.pop("source_claim_ids", None)
                try:
                    obj = build_entity(ent, props)
                except Exception as exc:  # a value a type rejects: skip that node only
                    _logger.Logger.warn(
                        self.sketch_id,
                        {
                            "message": f"Skipped {ent.get('kind')} {ent.get('display') or ''}: {exc}"
                        },
                    )
                    continue
                if obj is None:
                    continue
                objs[eid] = obj
                self.create_node(obj)
            made = 0
            for subj, obj_id, label in links:
                a, b = objs.get(subj), objs.get(obj_id)
                if a is not None and b is not None and a is not b:
                    self.create_relationship(a, b, label)
                    made += 1
            self.log_graph_message(
                f"EDITH engine, {self.seed_kind} {query}: {len(objs) - (1 if seed_id else 0)} entities, "
                f"{made} links, run {run.get('run_id', '?')} ({run.get('status', '?')})"
            )
        return results
