"""A personal website: the highest-precision source there is, and the least used.

Everything here is the subject asserting something about themselves on a page
they control, in machine-readable form: schema.org JSON-LD (`name`, `jobTitle`,
`worksFor`, `alumniOf`, `address`, `sameAs`), `<link rel="me">`, and Open Graph
metadata. That is `self_published` evidence — strong about *what the account
claims*, and it does not by itself prove the domain belongs to the person.

The old EDITH found "James Madison University, Harrisonburg VA" by reading a
portfolio site's about page by hand. This is that, automated.

Most personal sites carry no JSON-LD at all, so the source also reads plain
HTML: `mailto:` and `tel:` links, and "<role> at <Org>" phrases in headings and
`<title>`. It follows up to three same-domain about, contact and team pages
linked from the first page (four fetches per site at most) and never reads a
page whose final address is off the seed's domain.
"""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from ..model import Basis, Entity, Kind, Match, Predicate
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult


MAX_FETCHES = 4  # the first page plus at most three about/contact/team pages
_FOLLOW_WORDS = ("about", "contact", "team")
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})


class _Page(HTMLParser):
    """Collect the only parts of a page that carry identity, and ignore the rest."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.scripts: list[str] = []
        self.metas: dict[str, str] = {}
        self.me_links: list[str] = []
        self.links: list[str] = []  # every <a href>, in page order
        self.headings: list[str] = []
        self.title = ""
        self._capture: str | None = None
        self._buf: list[str] = []
        self._heading: list[str] | None = None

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
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag in _HEADING_TAGS:
            self._heading = []

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._buf.append(data)
        if self._heading is not None:
            self._heading.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in _HEADING_TAGS and self._heading is not None:
            text = " ".join("".join(self._heading).split())
            if text:
                self.headings.append(text[:300])
            self._heading = None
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


# --- same-domain crawling ------------------------------------------------------

def _host(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").casefold()
    except ValueError:
        return ""
    return host.removeprefix("www.")


def _page_key(url: str) -> str:
    """One key per page, so the seed and its trailing-slash twin are not fetched twice."""
    parts = urlsplit(url)
    path = parts.path.rstrip("/") or "/"
    return f"{_host(url)}{path}?{parts.query}"


_FOLLOW_RE = re.compile(
    r"^(?:our-|the-|meet-the-|meet-our-)?(" + "|".join(_FOLLOW_WORDS) + r")(?:-?(?:us|me))?$"
)


def _follow_word(url: str) -> str | None:
    """`about`, `contact` or `team` when the page's last path segment is one, else None.

    `/about`, `/about-us`, `/contact.html`, `/our-team` qualify; `/blog/about-my-summer`
    does not, so a blog post never spends the fetch budget.
    """
    segments = [s for s in urlsplit(url).path.casefold().split("/") if s]
    if not segments:
        return None
    stem = segments[-1].rsplit(".", 1)[0].replace("_", "-")
    m = _FOLLOW_RE.match(stem)
    return m.group(1) if m else None


def _pages_to_follow(links: list[str], base: str, seed_host: str, seen: set[str]) -> list[str]:
    """Up to three same-domain pages, one per kind, in the order the page links them."""
    picked: dict[str, str] = {}
    for href in links:
        href = href.strip()
        if not href or href.startswith("#"):
            continue
        try:
            absolute = urljoin(base, href)
            parts = urlsplit(absolute)
        except ValueError:
            continue
        if parts.scheme not in ("http", "https") or _host(absolute) != seed_host:
            continue
        absolute = urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))
        word = _follow_word(absolute)
        if word is None or word in picked or _page_key(absolute) in seen:
            continue
        picked[word] = absolute
        if len(picked) >= MAX_FETCHES - 1:
            break
    return list(picked.values())


# --- plain-HTML facts ------------------------------------------------------------

_ORG_WORD = r"(?:[A-Z0-9][\w&'.\-]*|of|the|and|for|&)"
_ORG = rf"(?P<org>[A-Z0-9][\w&'.\-]*(?:\s+{_ORG_WORD}){{0,7}})"
_AFFIL_RE = re.compile(rf"(?:\b(?P<at>at)\s+|@\s*|\b(?P<of>of|for)\s+){_ORG}")
_SEGMENT_SPLIT = re.compile(r"\s+[|·•–—\-]\s+|[|·•–—,;]")
_TRAILING_JUNK = re.compile(r"(?:\s+(?:of|the|and|for|&))+$|[.\-']+$")

_STUDY_WORDS = frozenset(
    "student studying studies study alum alumna alumnus alumni graduate grad undergrad "
    "undergraduate phd ph.d postgrad postgraduate".split()
)
_WORK_WORDS = frozenset(
    "engineer developer designer manager founder co-founder cofounder ceo cto cfo coo cio "
    "director intern analyst consultant scientist researcher lead officer president vp "
    "partner owner architect specialist associate administrator editor writer reporter "
    "teacher professor lecturer instructor coordinator technician programmer head works working "
    "work employed employee staff recruiter attorney lawyer nurse physician".split()
)
# "<word> of X" only reads as employment after these; "Head of Engineering" is a team, not an org.
_OF_WORDS = frozenset("founder co-founder cofounder ceo cto owner president".split())
_FOR_WORDS = frozenset("works working work".split())


def _affiliations(text: str) -> list[tuple[Predicate, str]]:
    """`Engineer at Acme Corp` -> WORKS_AT; `Student at Example University` -> STUDIES_AT.

    Only phrases with a role or study word before the organization count; a bare
    organization name in a heading says nothing about how the subject relates to it.
    """
    found: list[tuple[Predicate, str]] = []
    for segment in _SEGMENT_SPLIT.split(text):
        prev_end = 0
        for m in _AFFIL_RE.finditer(segment):
            # The role words that count are the ones since the last accepted phrase,
            # so "Engineer at Acme and student at Example University" reads as two.
            lead_words = re.findall(r"[a-z][a-z.\-]*", segment[prev_end:m.start()].casefold())
            raw_org, org_end = m.group("org"), m.end()
            # "Founder of Widget Labs and Engineer at Acme": the run of capitals stops
            # where a new role starts, and that role is left for the next phrase.
            for joiner in re.finditer(r"\s+(?:and|&)\s+([A-Za-z][\w.\-]*)", raw_org):
                if joiner.group(1).casefold() in _WORK_WORDS | _STUDY_WORDS:
                    org_end = m.start("org") + joiner.start()
                    raw_org = raw_org[: joiner.start()]
                    break
            org = _TRAILING_JUNK.sub("", raw_org).strip()
            if not org:
                continue
            if m.group("of"):
                allowed = _OF_WORDS if m.group("of") == "of" else _FOR_WORDS
                if not lead_words or lead_words[-1] not in allowed:
                    continue
                predicate = Predicate.WORKS_AT
            elif _STUDY_WORDS.intersection(lead_words):
                predicate = Predicate.STUDIES_AT
            elif _WORK_WORDS.intersection(lead_words):
                predicate = Predicate.WORKS_AT
            else:
                continue
            found.append((predicate, org))
            prev_end = org_end
    return found


def _mailto(href: str) -> list[str]:
    if not href.casefold().startswith("mailto:"):
        return []
    addresses = unquote(href[7:].split("?", 1)[0])
    return [a.strip() for a in addresses.split(",") if a.strip()]


def _tel(href: str) -> str:
    if not href.casefold().startswith("tel:"):
        return ""
    return unquote(href[4:].split(";", 1)[0]).strip()


class WebsiteSource(Source):
    """[website] JSON-LD, rel=me, Open Graph, mailto/tel and role phrases from a site the subject controls."""

    meta = SourceMeta(
        name="website",
        label="Website / JSON-LD",
        accepts=frozenset({Kind.URL, Kind.DOMAIN}),
        produces=frozenset(
            {Kind.NAME, Kind.ORGANIZATION, Kind.LOCATION, Kind.ACCOUNT, Kind.URL, Kind.EMAIL, Kind.PHONE}
        ),
        basis=Basis.SELF,
        cost=Cost.FREE,
        rate=RateLimit(per_minute=30, concurrency=2),
        citation="https://schema.org/Person",
    )

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        url = subject.value if subject.kind is Kind.URL else f"https://{subject.value}/"
        seed_host = _host(url)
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

        totals = _Totals()
        _read_page(ctx, subject, page, url, totals)

        subject.attrs.update(
            {
                "title": page.title[:300],
                "description": page.metas.get("og:description", "")[:500],
            }
        )

        # The first page decides what to follow; links are resolved against where
        # it actually landed, but only pages on the seed's own domain qualify.
        base = str(response.url) if response.url else url
        seen = {_page_key(url), _page_key(base)}
        followed: list[str] = []
        complete = True
        for next_url in _pages_to_follow(page.links, base, seed_host, seen):
            seen.add(_page_key(next_url))
            try:
                sub = await ctx.fetch(next_url, max_bytes=2 * 1024 * 1024)
            except Exception as e:  # one page failing is not the run failing
                ctx.note(f"could not fetch {next_url}: {type(e).__name__}")
                complete = False
                continue
            if sub.status_code in (404, 410):
                continue
            if sub.status_code != 200:
                ctx.note(f"{next_url} answered {sub.status_code}")
                complete = False
                continue
            landed = str(sub.url) if sub.url else next_url
            if _host(landed) != seed_host:
                ctx.note(f"{next_url} redirected off the site; ignored")
                continue
            sub_page = _Page()
            try:
                sub_page.feed(sub.text)
            except Exception:
                ctx.note(f"{next_url} is unparseable HTML")
                complete = False
                continue
            followed.append(landed)
            _read_page(ctx, subject, sub_page, landed, totals)

        return ctx.result(
            complete=complete,
            stats={
                "found": totals.found,
                "json_ld_objects": totals.objects,
                "persons": totals.persons,
                "rel_me": totals.rel_me,
                "emails": len(totals.emails),
                "phones": len(totals.phones),
                "affiliations": len(totals.affiliations),
                "pages_followed": followed,
            },
        )


class _Totals:
    """What every page of one site added up to, for stats and `found`."""

    def __init__(self) -> None:
        self.objects = 0
        self.persons = 0
        self.rel_me = 0
        self.names: set[str] = set()
        self.emails: set[str] = set()
        self.phones: set[str] = set()
        self.affiliations: set[tuple[str, str]] = set()

    @property
    def found(self) -> bool:
        return bool(
            self.names or self.rel_me or self.persons
            or self.emails or self.phones or self.affiliations
        )


def _read_page(ctx: SourceContext, subject: Entity, page: _Page, url: str, totals: _Totals) -> None:
    """Every self-published fact on one page, as claims on the subject."""
    objects = _flatten(page.scripts)
    persons = [obj for obj in objects if _is_person(obj)]
    totals.objects += len(objects)
    totals.persons += len(persons)
    totals.rel_me += len(page.me_links)

    def link(predicate: Predicate, kind: Kind, raw: str, proof: str = "machine-readable page") -> Entity | None:
        try:
            target = ctx.entity(kind, raw)
        except ValueError:
            return None
        ctx.claim(subject, predicate, target, basis=Basis.SELF, url=url, raw=proof)
        return target

    for person in persons:
        if name := _name_of(person.get("name")):
            totals.names.add(name)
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

    for href in page.links:
        for address in _mailto(href):
            if target := link(Predicate.HAS_EMAIL, Kind.EMAIL, address, "mailto link"):
                totals.emails.add(target.value)
        if number := _tel(href):
            if target := link(Predicate.HAS_PHONE, Kind.PHONE, number, "tel link"):
                totals.phones.add(target.value)

    for text in ([page.title] if page.title else []) + page.headings:
        for predicate, org in _affiliations(text):
            if target := link(predicate, Kind.ORGANIZATION, org, f"heading: {text[:200]}"):
                totals.affiliations.add((predicate.value, target.value))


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
