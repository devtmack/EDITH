"""A personal website: the highest-precision source there is, and the least used.

Everything here is the subject asserting something about themselves on a page
they control, in machine-readable form: schema.org JSON-LD (`name`, `jobTitle`,
`worksFor`, `alumniOf`, `address`, `sameAs`), `<link rel="me">`, and Open Graph
metadata. That is `self_published` evidence — strong about *what the account
claims*, and it does not by itself prove the domain belongs to the person.

The old EDITH found "James Madison University, Harrisonburg VA" by reading a
portfolio site's about page by hand. This is that, automated.
"""

from __future__ import annotations

import json
from html.parser import HTMLParser

from ..model import Basis, Entity, Kind, Match, Predicate
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult


class _Page(HTMLParser):
    """Collect the only parts of a page that carry identity, and ignore the rest."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.scripts: list[str] = []
        self.metas: dict[str, str] = {}
        self.me_links: list[str] = []
        self.title = ""
        self._capture: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key and a.get("content"):
                self.metas.setdefault(key, a["content"])
        elif tag == "link":
            if "me" in (a.get("rel") or "").lower().split() and a.get("href"):
                self.me_links.append(a["href"])
        elif tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self._capture, self._buf = "script", []
        elif tag == "title":
            self._capture, self._buf = "title", []

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._capture == "script" and tag == "script":
            self.scripts.append("".join(self._buf))
            self._capture = None
        elif self._capture == "title" and tag == "title":
            self.title = "".join(self._buf).strip()
            self._capture = None


def _flatten(scripts: list[str]) -> list[dict]:
    """Every JSON-LD object on the page, following @graph."""
    out: list[dict] = []
    stack: list[object] = []
    for raw in scripts:
        try:
            stack.append(json.loads(raw))
        except ValueError:
            continue
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            out.append(item)
            graph = item.get("@graph")
            if isinstance(graph, list):
                stack.extend(graph)
    return out


def _is_person(obj: dict) -> bool:
    types = obj.get("@type")
    if isinstance(types, str):
        return types == "Person"
    if isinstance(types, list):
        return "Person" in types
    return False


def _name_of(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return str(value.get("name") or "").strip()
    return ""


def _place_of(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        parts = [
            value.get("addressLocality"),
            value.get("addressRegion"),
            value.get("addressCountry"),
        ]
        return ", ".join(p for p in parts if isinstance(p, str) and p.strip())
    return ""


def _as_list(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str)]
    return []


class WebsiteSource(Source):
    """[website] JSON-LD, rel=me and Open Graph from a page the subject controls."""

    meta = SourceMeta(
        name="website",
        label="Website / JSON-LD",
        accepts=frozenset({Kind.URL, Kind.DOMAIN}),
        produces=frozenset(
            {Kind.NAME, Kind.ORGANIZATION, Kind.LOCATION, Kind.ACCOUNT, Kind.URL}
        ),
        basis=Basis.SELF,
        cost=Cost.FREE,
        rate=RateLimit(per_minute=30, concurrency=2),
        citation="https://schema.org/Person",
    )

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        url = subject.value if subject.kind is Kind.URL else f"https://{subject.value}/"
        response = await ctx.fetch(url, max_bytes=2 * 1024 * 1024)

        if response.status_code in (404, 410):
            return ctx.result(stats={"found": False, "status": response.status_code})
        if response.status_code != 200:
            return ctx.result(complete=False, stats={"status": response.status_code})

        page = _Page()
        try:
            page.feed(response.text)
        except Exception:  # malformed HTML is not a run failure
            return ctx.result(complete=False, stats={"reason": "unparseable HTML"})

        objects = _flatten(page.scripts)
        persons = [obj for obj in objects if _is_person(obj)]

        def link(predicate: Predicate, kind: Kind, raw: str) -> None:
            try:
                target = ctx.entity(kind, raw)
            except ValueError:
                return
            ctx.claim(subject, predicate, target, basis=Basis.SELF, url=url, raw="machine-readable page")

        names: set[str] = set()
        for person in persons:
            if name := _name_of(person.get("name")):
                names.add(name)
                link(Predicate.HAS_NAME, Kind.NAME, name)
            if description := str(person.get("description") or "").strip():
                ctx.claim(subject, Predicate.HAS_BIO, description[:2000], basis=Basis.SELF, url=url)
            for key, predicate in (("worksFor", Predicate.WORKS_AT), ("alumniOf", Predicate.STUDIES_AT)):
                if org := _name_of(person.get(key)):
                    link(predicate, Kind.ORGANIZATION, org)
            if place := _place_of(person.get("address")):
                link(Predicate.LOCATED_IN, Kind.LOCATION, place)
            if home := str(person.get("url") or "").strip():
                link(Predicate.HAS_URL, Kind.URL, home)
            for same in _as_list(person.get("sameAs")):
                _link_profile(ctx, subject, same, url)

        for href in page.me_links:
            _link_profile(ctx, subject, href, url)

        subject.attrs.update(
            {
                "title": page.title[:300],
                "description": page.metas.get("og:description", "")[:500],
            }
        )

        return ctx.result(
            stats={
                "found": bool(names or page.me_links or persons),
                "json_ld_objects": len(objects),
                "persons": len(persons),
                "rel_me": len(page.me_links),
            }
        )


def _link_profile(ctx: SourceContext, subject: Entity, href: str, page_url: str) -> None:
    """A self-declared profile link. Account if it parses as one, URL otherwise."""
    href = href.strip()
    if not href:
        return
    try:
        target = ctx.entity(Kind.ACCOUNT, href)
        predicate = Predicate.HAS_ACCOUNT
    except ValueError:
        try:
            target = ctx.entity(Kind.URL, href)
            predicate = Predicate.HAS_URL
        except ValueError:
            return
    ctx.claim(
        subject, predicate, target, basis=Basis.SELF, match=Match.HANDLE,
        url=page_url, raw="declared on own site",
    )
