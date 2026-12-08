"""Lay out a case's findings as a link graph for the case page.

The subject (what was searched) sits in the middle. Accounts, identifiers the
accounts listed, and breaches (names only) sit on one or two rings around it.
Positions are in a 900 x 520 box; the page draws them as SVG.
"""

from __future__ import annotations

import math
import re

from .correlate import BREACH_MODULES, Profile

W, H = 900, 520
CX, CY = W / 2, H / 2 - 10
SKIP_MODULES = {"leads", "image_metadata", "image_geolocate"}
KIND_ICON = {"username": "person", "email": "envelope", "phone": "phone", "name": "id-number", "image": "media"}
IDENT_KINDS = (("emails", "email", "Email"), ("usernames", "username", "Username"), ("names", "name", "Name"))
_RANK = {"high": 0, "medium": 1, "low": 2}


def _short(s: str, n: int = 20) -> str:
    s = str(s)
    return s if len(s) <= n else s[: n - 1] + "…"


def _host(url: str) -> str:
    m = re.match(r"^https?://([^/]+)(/.*)?$", url or "")
    return (m.group(1) + (m.group(2) or "")).removeprefix("www.") if m else ""


def _ring(count: int, rx: float, ry: float, offset: float = 0.0) -> list[tuple[float, float]]:
    return [
        (round(CX + rx * math.cos(offset + 2 * math.pi * i / count - math.pi / 2), 1),
         round(CY + ry * math.sin(offset + 2 * math.pi * i / count - math.pi / 2), 1))
        for i in range(count)
    ]


def case_graph(case: dict, groups: dict[str, list[dict]], labels: dict[str, str], profile: Profile,
               max_nodes: int = 30) -> dict:
    """Nodes and edges for a text case; empty for a photo case or no findings."""
    if case["kind"] == "image":
        return {"nodes": [], "edges": []}
    root = {
        "id": "n0", "cls": "root", "icon": KIND_ICON.get(case["kind"], "search"),
        "name": case["query"], "sub": case["kind"].capitalize(), "url": "", "props": [], "root": True,
    }
    accounts, breaches = [], {}
    for module, items in groups.items():
        if module in SKIP_MODULES:
            continue
        for f in items:
            if f["data"].get("lead"):
                continue
            if module in BREACH_MODULES:
                key = re.sub(r"[^a-z0-9]", "", str(f["data"].get("breach") or f["site"]).lower())
                b = breaches.setdefault(key, {"f": f, "sources": []})
                b["sources"].append(labels.get(module, module))
            else:
                accounts.append((module, f))
    accounts.sort(key=lambda mf: (_RANK.get(mf[1]["effective"], 3), mf[1]["site"].lower()))

    others: list[dict] = []
    edges: list[tuple[str, str, str]] = []
    room = max_nodes
    acct_nodes = []
    for module, f in accounts[: max(0, room - min(len(breaches), 8) - 4)]:
        n = {
            "id": f"n{len(others) + 1}", "cls": "acct" + (" low" if f["effective"] == "low" else ""),
            "icon": "endorsed" if f["corroborated"] else "globe-network",
            "name": f["site"], "sub": _host(f.get("url", "")) or labels.get(module, module),
            "url": f.get("url", ""),
            "props": [("Site", f["site"]), ("Confidence", f["effective"].capitalize()),
                      ("Found by", labels.get(module, module))]
            + ([("Confirmed", "Found by 2 or more tools")] if f["corroborated"] else [])
            + ([("Details", f["summary"])] if f.get("summary") else [])
            + [(e["what"], e["date"]) for e in (f["data"].get("events") or [])[:4]
               if isinstance(e, dict) and e.get("what") and e.get("date")]
            + ([("Bio", str(f["data"]["bio"])[:300])] if f["data"].get("bio") else [])
            + [(k.replace("_", " ").capitalize(), "{:,}".format(v)) for k, v in (f["data"].get("stats") or {}).items()
               if isinstance(v, int)][:4],
            "data": f["data"],
            "avatar": [f["id"], 0] if f["data"].get("avatars") and f.get("id") else None,
        }
        others.append(n)
        acct_nodes.append(n)
        edges.append(("n0", n["id"], "account"))

    case_q = case["query"].lower()
    for key, kind, label in IDENT_KINDS:
        for value, count in profile.identifiers.get(key, [])[:3]:
            if value.lower() == case_q or len(others) >= room - min(len(breaches), 8):
                continue
            n = {"id": f"n{len(others) + 1}", "cls": "ident", "icon": KIND_ICON[kind], "name": value,
                 "sub": label, "url": "", "props": [("Type", label), ("Reported by", f"{count} source" + ("s" if count != 1 else ""))],
                 "pivot": (kind, value)}
            others.append(n)
            linked = [a for a in acct_nodes if value in [str(v) for v in a["data"].get(key) or []]]
            for a in linked:
                edges.append((a["id"], n["id"], "lists"))
            if not linked:
                edges.append(("n0", n["id"], "linked"))

    for b in list(breaches.values())[: max(0, room - len(others))]:
        f, d = b["f"], b["f"]["data"]
        props = [("Breach", f["site"])]
        if d.get("breach_date"):
            props.append(("Date", str(d["breach_date"])))
        if d.get("pwn_count"):
            props.append(("Accounts", "{:,}".format(d["pwn_count"])))
        if d.get("data_classes"):
            props.append(("Exposed types", ", ".join(map(str, d["data_classes"]))))
        props.append(("Listed by", ", ".join(b["sources"])))
        n = {"id": f"n{len(others) + 1}", "cls": "warn", "icon": "warning-sign", "name": f["site"],
             "sub": (str(d.get("breach_date"))[:4] + " breach") if d.get("breach_date") else "Breach",
             "url": "", "props": props, "breach": True}
        others.append(n)
        edges.append(("n0", n["id"], "in breach"))

    if not others:
        return {"nodes": [], "edges": []}
    if len(others) <= 12:
        spots = _ring(len(others), 320, 185)
    else:
        inner = len(others) // 3
        spots = _ring(inner, 200, 115, 0.3) + _ring(len(others) - inner, 395, 205)
    root["x"], root["y"] = CX, CY
    for n, (x, y) in zip(others, spots):
        n["x"], n["y"] = x, y
    for n in [root, *others]:
        n["label"] = _short(n["name"])
        n["sublabel"] = _short(n["sub"], 24)
        n.pop("data", None)
    by_id = {n["id"]: n for n in [root, *others]}
    return {
        "nodes": [root, *others],
        "edges": [{"a": by_id[a], "b": by_id[b], "label": lbl} for a, b, lbl in edges],
        "accounts": len(acct_nodes),
        "breaches": sum(1 for n in others if n.get("breach")),
    }


def breach_years(groups: dict[str, list[dict]]) -> list[tuple[int, int, float]]:
    """(year, breach count, bar height in px) for the timeline strip."""
    years: dict[int, set] = {}
    for module in BREACH_MODULES:
        for f in groups.get(module, []):
            m = re.match(r"(\d{4})", str(f["data"].get("breach_date") or ""))
            if m:
                years.setdefault(int(m.group(1)), set()).add(f["site"].lower())
    if not years:
        return []
    lo, hi = min(years), max(years)
    lo = min(lo, hi - 9)
    top = max(len(v) for v in years.values())
    return [(y, len(years.get(y, ())), round(len(years.get(y, ())) / top * 56, 1)) for y in range(lo, hi + 1)]
