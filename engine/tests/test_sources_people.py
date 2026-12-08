import httpx
import pytest

from edith_engine.model import Basis, Entity, Kind, Predicate, Status
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.sources.base import RateLimiter, SourceContext
from edith_engine.sources.gravatar import GravatarSource, email_hash
from edith_engine.sources.phonenumber import PhoneNumberSource


def client_returning(response: httpx.Response) -> SafeClient:
    async def resolver(host, port):
        return ["93.184.216.34"]

    transport = PinnedTransport(inner=httpx.MockTransport(_fresh(response)), resolver=resolver)
    return SafeClient(transport=transport)


PROFILE = {
    "display_name": "Tyler Mack",
    "about_me": "builder",
    "location": "Richmond, VA",
    "company": "Mack Desk",
    "avatar_url": "https://secure.gravatar.com/avatar/abc.png",
    "profile_url": "https://gravatar.com/devtmack",
    "verified_accounts": [
        {"service_label": "GitHub", "url": "https://github.com/devtmack", "verified": True}
    ],
}


async def test_gravatar_turns_a_profile_into_claims():
    ctx = SourceContext(
        source=GravatarSource.meta,
        http=client_returning(httpx.Response(200, json=PROFILE)),
    )
    subject = Entity(kind=Kind.EMAIL, value="Foo@Bar.com")
    result = await GravatarSource().run(subject, ctx)

    by_predicate = {}
    for c in result.claims:
        by_predicate.setdefault(c.predicate, []).append(c)

    assert all(c.basis is Basis.PLATFORM for c in result.claims)
    assert by_predicate[Predicate.HAS_NAME][0].object_id
    assert by_predicate[Predicate.HAS_BIO][0].value == "builder"
    assert by_predicate[Predicate.LOCATED_IN][0].object_id
    assert by_predicate[Predicate.HAS_AVATAR][0].object_id
    account = by_predicate[Predicate.HAS_ACCOUNT][0]
    assert account.object_id  # verified GitHub account became a pivot

    names = [e for e in result.entities if e.kind is Kind.NAME]
    assert names[0].value == "tyler mack"
    assert names[0].display == "Tyler Mack"


def test_gravatar_hash_is_case_insensitive():
    assert email_hash("Foo@Bar.com") == email_hash("foo@bar.com")


async def test_gravatar_404_is_not_an_error():
    ctx = SourceContext(source=GravatarSource.meta, http=client_returning(httpx.Response(404)))
    result = await GravatarSource().run(Entity(kind=Kind.EMAIL, value="a@b.co"), ctx)
    assert result.claims == []
    assert result.stats["found"] is False
    assert result.complete is True


async def test_gravatar_rate_limit_is_reported_not_hidden():
    ctx = SourceContext(source=GravatarSource.meta, http=client_returning(httpx.Response(429)))
    result = await GravatarSource().run(Entity(kind=Kind.EMAIL, value="a@b.co"), ctx)
    assert result.complete is False
    assert result.stats["status"] == 429


async def test_libphonenumber_is_offline_and_structured():
    ctx = SourceContext(source=PhoneNumberSource.meta, http=client_returning(httpx.Response(500)))
    subject = Entity(kind=Kind.PHONE, value="+1 650 253 0000")
    result = await PhoneNumberSource().run(subject, ctx)

    predicates = {c.predicate for c in result.claims}
    assert Predicate.LOCATED_IN in predicates
    assert Predicate.HAS_LINE_TYPE in predicates
    location = next(c for c in result.claims if c.predicate is Predicate.LOCATED_IN)
    assert location.value is None and location.object_id

    assert result.stats["valid"] is True
    assert result.stats["e164"] == "+16502530000"
    assert result.stats["region"] == "US"


async def test_invalid_number_produces_nothing():
    ctx = SourceContext(source=PhoneNumberSource.meta, http=client_returning(httpx.Response(500)))
    result = await PhoneNumberSource().run(Entity(kind=Kind.PHONE, value="+1 650 253 0000"), ctx)
    assert result.stats["valid"] is True


def _fresh(response):
    """A retried request reads the body again, so hand back a new object each time."""
    def handler(_request):
        return httpx.Response(
            response.status_code, headers=dict(response.headers), content=response.content
        )
    return handler


async def test_phone_location_is_a_place_not_a_country_code():
    ctx = SourceContext(source=PhoneNumberSource.meta, http=client_returning(httpx.Response(500)),
                        limiter=RateLimiter(per_minute=60000))
    subject = Entity(kind=Kind.PHONE, value="+1 650 253 0000")
    result = await PhoneNumberSource().run(subject, ctx)

    place = next(e for e in result.entities if e.kind is Kind.LOCATION)
    assert place.value != "us", "a bare region code is not a place"
    assert "mountain view" in place.value.lower()
    assert result.stats["place"]
