"""Website source depth: same-domain about/contact/team pages, mailto/tel, heading phrases.

Every identity here is made up and every domain is an IANA example domain.
"""

import httpx

from edith_engine.model import Basis, Entity, Kind, Predicate
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.sources.base import RateLimiter, SourceContext
from edith_engine.sources.website import MAX_FETCHES, WebsiteSource, _affiliations, _follow_word

# A personal site with no JSON-LD anywhere: the real-world case.
HOME = """<!doctype html><html><head><title>Jordan Example | Software Engineer at Acme Corp</title></head>
<body>
<nav>
  <a href="/">Home</a>
  <a href="/about/">About</a>
  <a href="/blog/about-my-summer">A post about my summer</a>
  <a href="contact.html">Contact</a>
  <a href="https://example.com/our-team">Team</a>
  <a href="https://other.example.net/about">Someone else's about page</a>
  <a href="https://sub.example.com/contact">A subdomain</a>
  <a href="#top">Top</a>
</nav>
<h1>Hi, I'm Jordan</h1>
</body></html>"""

ABOUT = """<html><head><title>About Jordan</title></head><body>
<h1>About me</h1>
<h2>Student at Example State University</h2>
<h3>Previously: Intern at Northwind Traders</h3>
<p>Welcome to my site.</p>
</body></html>"""

CONTACT = """<html><head><title>Contact</title></head><body>
<h1>Get in touch</h1>
<a href="mailto:jordan@example.com?subject=Hello">Email me</a>
<a href="mailto:JORDAN@example.com">Same address, other case</a>
<a href="tel:+1-540-555-0147">Call</a>
<a href="tel:12">Not a number</a>
</body></html>"""

TEAM = """<html><body><h2>Co-founder of Widget Labs</h2></body></html>"""


class Site:
    """A fake web: (host, path) -> a function returning a fresh response each call."""

    def __init__(self, pages: dict[tuple[str, str], object]) -> None:
        self.pages = pages
        self.requests: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        # PinnedTransport dials the resolved IP, so the site is in the Host header.
        host = request.headers["host"]
        self.requests.append(f"https://{host}{request.url.raw_path.decode()}")
        key = (host, request.url.path)
        page = self.pages.get(key)
        if page is None:
            return httpx.Response(404)
        if callable(page):
            return page()
        return httpx.Response(200, text=page, headers={"content-type": "text/html"})

    def client(self) -> SafeClient:
        async def resolver(host, port):
            return ["93.184.216.34"]

        return SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(self.handler), resolver=resolver))


def ctx_for(source, http):
    return SourceContext(source=source.meta, http=http, secrets={}, limiter=RateLimiter(per_minute=60000))


def standard_site() -> Site:
    return Site(
        {
            ("example.com", "/"): HOME,
            ("example.com", "/about/"): ABOUT,
            ("example.com", "/contact.html"): CONTACT,
            ("example.com", "/our-team"): TEAM,
            ("other.example.net", "/about"): '<a href="mailto:stranger@example.net">x</a>',
            ("sub.example.com", "/contact"): '<a href="mailto:sub@example.com">x</a>',
            ("example.com", "/blog/about-my-summer"): '<a href="mailto:blog@example.com">x</a>',
        }
    )


async def run(site: Site, value: str = "https://example.com/", kind: Kind = Kind.URL):
    source = WebsiteSource()
    subject = Entity(kind=kind, value=value)
    result = await source.run(subject, ctx_for(source, site.client()))
    return subject, result


def targets(result, predicate: Predicate, kind: Kind) -> set[str]:
    ids = {c.object_id for c in result.claims if c.predicate is predicate}
    return {e.value for e in result.entities if e.id in ids and e.kind is kind}


async def test_a_site_without_json_ld_still_gives_emails_phones_and_affiliations():
    site = standard_site()
    subject, result = await run(site)

    assert result.stats["json_ld_objects"] == 0
    assert result.stats["found"] is True
    assert result.complete is True

    assert targets(result, Predicate.HAS_EMAIL, Kind.EMAIL) == {"jordan@example.com"}
    assert targets(result, Predicate.HAS_PHONE, Kind.PHONE) == {"+15405550147"}
    assert targets(result, Predicate.WORKS_AT, Kind.ORGANIZATION) == {
        "acme corp", "northwind traders", "widget labs",
    }
    assert targets(result, Predicate.STUDIES_AT, Kind.ORGANIZATION) == {"example state university"}

    assert all(c.basis is Basis.SELF for c in result.claims)
    assert all(c.subject_id == subject.id for c in result.claims)

    # Each fact cites the page it was read from.
    email_claim = next(c for c in result.claims if c.predicate is Predicate.HAS_EMAIL)
    assert email_claim.source.url == "https://example.com/contact.html"
    assert email_claim.observations == 2, "the same address linked twice is one claim"
    school = next(c for c in result.claims if c.predicate is Predicate.STUDIES_AT)
    assert school.source.url == "https://example.com/about/"
    assert "Student at Example State University" in school.raw


async def test_only_about_contact_and_team_on_the_seed_domain_are_followed():
    site = standard_site()
    _, result = await run(site)

    assert len(site.requests) <= MAX_FETCHES == 4
    hosts = {httpx.URL(u).host for u in site.requests}
    assert hosts == {"example.com"}, "never fetches another domain or a subdomain"
    assert "https://example.com/blog/about-my-summer" not in site.requests
    assert sorted(result.stats["pages_followed"]) == [
        "https://example.com/about/",
        "https://example.com/contact.html",
        "https://example.com/our-team",
    ]
    emails = targets(result, Predicate.HAS_EMAIL, Kind.EMAIL)
    assert not emails & {"stranger@example.net", "sub@example.com", "blog@example.com"}


async def test_fetches_are_capped_at_four_and_one_page_per_kind():
    links = "".join(
        f'<a href="/{p}">x</a>'
        for p in ("about", "about-us", "aboutme", "contact", "contact-us", "team", "our-team", "meet-the-team")
    )
    pages = {("example.com", "/"): f"<html><body>{links}</body></html>"}
    for p in ("about", "about-us", "aboutme", "contact", "contact-us", "team", "our-team", "meet-the-team"):
        pages[("example.com", f"/{p}")] = "<html></html>"
    site = Site(pages)
    _, result = await run(site)

    assert len(site.requests) == 4
    assert [httpx.URL(u).path for u in site.requests] == ["/", "/about", "/contact", "/team"]
    assert len(result.stats["pages_followed"]) == 3


class LandingClient:
    """Stands in for SafeClient when a test needs to say where a fetch *landed*.

    SafeClient follows redirects itself; all a source sees is the final URL on
    the response. This fakes that final URL directly.
    """

    def __init__(self, pages: dict[str, tuple[str, str]]) -> None:
        self.pages = pages  # requested URL -> (landed URL, body)
        self.requests: list[str] = []

    async def get(self, url: str, **kw):
        return await self.request("GET", url, **kw)

    async def request(self, method: str, url: str, **kw):
        self.requests.append(url)
        if url not in self.pages:
            return httpx.Response(404, request=httpx.Request("GET", url))
        landed, body = self.pages[url]
        return httpx.Response(200, text=body, request=httpx.Request("GET", landed))


async def test_a_page_that_lands_off_the_site_is_not_read():
    http = LandingClient(
        {
            "https://example.com/": ("https://example.com/", '<a href="/about">About</a>'),
            "https://example.com/about": (
                "https://elsewhere.example.org/about",
                '<h1>Engineer at Evil Corp</h1><a href="mailto:evil@example.org">x</a>',
            ),
        }
    )
    source = WebsiteSource()
    result = await source.run(Entity(kind=Kind.URL, value="https://example.com/"), ctx_for(source, http))

    assert http.requests == ["https://example.com/", "https://example.com/about"]
    assert result.claims == []
    assert result.stats["pages_followed"] == []
    assert any("redirected off the site" in n for n in result.notes)


async def test_links_resolve_against_where_the_first_page_landed():
    # example.com/ -> example.com/home/ ; a relative "about" is /home/about, still on the site
    http = LandingClient(
        {
            "https://example.com/": ("https://example.com/home/", '<a href="about">About</a>'),
            "https://example.com/home/about": ("https://example.com/home/about", '<a href="mailto:jordan@example.com">x</a>'),
        }
    )
    source = WebsiteSource()
    result = await source.run(Entity(kind=Kind.URL, value="https://example.com/"), ctx_for(source, http))
    assert targets(result, Predicate.HAS_EMAIL, Kind.EMAIL) == {"jordan@example.com"}


async def test_a_failing_subpage_marks_the_run_incomplete_but_keeps_what_was_found():
    site = Site(
        {
            ("example.com", "/"): '<title>Developer at Acme Corp</title><a href="/contact">Contact</a><a href="/about">About</a>',
            ("example.com", "/contact"): lambda: httpx.Response(503),
            # /about is a 404: a page that is not there is not a failure
        }
    )
    _, result = await run(site)

    assert result.complete is False, "a contact page we could not read may hide an address"
    assert targets(result, Predicate.WORKS_AT, Kind.ORGANIZATION) == {"acme corp"}


async def test_a_missing_subpage_is_not_a_failure():
    site = Site({("example.com", "/"): '<a href="/about">About</a>'})
    _, result = await run(site)
    assert result.complete is True
    assert result.stats["found"] is False


async def test_www_and_bare_domain_count_as_the_same_site():
    site = Site(
        {
            ("example.com", "/"): '<a href="https://www.example.com/contact">Contact</a>',
            ("www.example.com", "/contact"): '<a href="mailto:jordan@example.com">x</a>',
        }
    )
    _, result = await run(site)
    assert targets(result, Predicate.HAS_EMAIL, Kind.EMAIL) == {"jordan@example.com"}


async def test_a_domain_seed_crawls_too():
    site = standard_site()
    _, result = await run(site, "example.com", Kind.DOMAIN)
    assert targets(result, Predicate.HAS_PHONE, Kind.PHONE) == {"+15405550147"}


async def test_mailto_with_several_addresses_and_a_query():
    site = Site(
        {("example.com", "/"): '<a href="mailto:a@example.com,%20b@example.com?cc=c@example.com&subject=hi">x</a>'}
    )
    _, result = await run(site)
    assert targets(result, Predicate.HAS_EMAIL, Kind.EMAIL) == {"a@example.com", "b@example.com"}


def test_affiliation_phrases():
    assert _affiliations("Jordan Example — Software Engineer at Acme Corp") == [(Predicate.WORKS_AT, "Acme Corp")]
    assert _affiliations("Senior Designer @ Northwind Traders.") == [(Predicate.WORKS_AT, "Northwind Traders")]
    assert _affiliations("PhD candidate at Example Institute of Technology") == [
        (Predicate.STUDIES_AT, "Example Institute of Technology")
    ]
    assert _affiliations("Engineer at Acme and student at Example University") == [
        (Predicate.WORKS_AT, "Acme"),
        (Predicate.STUDIES_AT, "Example University"),
    ]
    assert _affiliations("Founder of Widget Labs and Engineer at Acme") == [
        (Predicate.WORKS_AT, "Widget Labs"),
        (Predicate.WORKS_AT, "Acme"),
    ]
    assert _affiliations("Head of Engineering at Acme") == [(Predicate.WORKS_AT, "Acme")]
    assert _affiliations("Works for Barnes and Noble") == [(Predicate.WORKS_AT, "Barnes and Noble")]
    # No role word, no claim: a bare place or org says nothing about the subject.
    assert _affiliations("Live at Red Rocks") == []
    assert _affiliations("Example State University") == []


def test_follow_words():
    assert _follow_word("https://example.com/about") == "about"
    assert _follow_word("https://example.com/about-us/") == "about"
    assert _follow_word("https://example.com/contact.html") == "contact"
    assert _follow_word("https://example.com/meet_the_team") == "team"
    assert _follow_word("https://example.com/blog/about-my-summer") is None
    assert _follow_word("https://example.com/teams") is None
    assert _follow_word("https://example.com/") is None
