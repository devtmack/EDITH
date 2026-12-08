"""Twilio Lookup source, against canned replies. No keys, no network.

The number is a reserved fictional US number (555-01xx); the names are made up.
"""

import asyncio
import base64

import httpx

from edith_engine.model import Basis, Entity, Kind, Match, Predicate
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.sources.base import RateLimiter, SourceContext, describe
from edith_engine.sources.twilio import TwilioLookupSource

NUMBER = "+12025550123"
KEYS = {"TWILIO_ACCOUNT_SID": "ACtest", "TWILIO_AUTH_TOKEN": "secret"}


def client(reply, calls: list[httpx.Request]) -> SafeClient:
    async def resolver(host, port):
        return ["93.184.216.34"]

    def handler(request):
        calls.append(request)
        if request.headers.get("host", "").split(":")[0] != "lookups.twilio.com":
            return httpx.Response(404)
        return reply()  # a fresh Response per call

    return SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(handler), resolver=resolver))


async def _no_sleep(_seconds):
    return None


def run(reply, secrets=None):
    calls: list[httpx.Request] = []
    source = TwilioLookupSource()
    ctx = SourceContext(
        source=source.meta, http=client(reply, calls), secrets=dict(KEYS, **(secrets or {})),
        limiter=RateLimiter(per_minute=60000), sleep=_no_sleep,
    )
    subject = Entity(kind=Kind.PHONE, value=NUMBER)
    result = asyncio.run(source.run(subject, ctx))
    return subject, result, calls


def ok(body):
    return lambda: httpx.Response(200, json=body)


LINE = {
    "carrier_name": "Example Wireless",
    "type": "mobile",
    "error_code": None,
    "mobile_country_code": "310",
    "mobile_network_code": "999",
}
CNAM = {"caller_name": "JANE DOE", "caller_type": "CONSUMER", "error_code": None}


def body(**extra):
    base = {"phone_number": NUMBER, "valid": True, "country_code": "US", "line_type_intelligence": LINE}
    base.update(extra)
    return base


def test_off_without_keys():
    source = TwilioLookupSource()
    assert source.enabled({})[0] is False
    assert source.enabled({"TWILIO_ACCOUNT_SID": "ACtest"})[0] is False
    assert source.enabled(KEYS)[0] is True
    row = describe([source], {})[0]
    assert row["on"] is False and row["cost"] == "paid"
    assert row["requires"] == ["TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN"]


def test_carrier_claim_with_basic_auth():
    subject, result, calls = run(ok(body()))
    assert result.complete
    assert len(calls) == 1
    req = calls[0]
    assert req.url.path == f"/v2/PhoneNumbers/{NUMBER}"
    assert req.url.params["Fields"] == "line_type_intelligence"
    expected = base64.b64encode(b"ACtest:secret").decode()
    assert req.headers["authorization"] == f"Basic {expected}"

    [claim] = result.claims
    assert claim.subject_id == subject.id
    assert claim.predicate is Predicate.HAS_CARRIER
    assert claim.value == "Example Wireless"
    assert claim.basis is Basis.PLATFORM
    assert result.stats["line_type"] == "mobile"
    # No caller name asked for, so none is claimed even if one were sent.
    assert not any(c.predicate is Predicate.HAS_NAME for c in result.claims)


def test_caller_name_only_when_enabled():
    _, off, calls_off = run(ok(body(caller_name=CNAM)))
    assert "caller_name" not in calls_off[0].url.params["Fields"]
    assert not any(c.predicate is Predicate.HAS_NAME for c in off.claims)

    subject, on, calls_on = run(ok(body(caller_name=CNAM)), {"TWILIO_CALLER_NAME": "true"})
    assert calls_on[0].url.params["Fields"] == "line_type_intelligence,caller_name"
    assert on.complete
    [name_claim] = [c for c in on.claims if c.predicate is Predicate.HAS_NAME]
    [name] = [e for e in on.entities if e.kind is Kind.NAME]
    assert name_claim.subject_id == subject.id
    assert name_claim.object_id == name.id
    assert name_claim.match is Match.NAME, "CNAM is a name record, not an identity"
    assert name_claim.basis is Basis.PLATFORM
    assert on.stats["caller_type"] == "CONSUMER"


def test_caller_name_flag_must_say_true():
    _, result, calls = run(ok(body(caller_name=CNAM)), {"TWILIO_CALLER_NAME": "false"})
    assert "caller_name" not in calls[0].url.params["Fields"]
    assert not any(c.predicate is Predicate.HAS_NAME for c in result.claims)


def test_empty_caller_name_is_no_claim():
    empty = {"caller_name": None, "caller_type": None, "error_code": None}
    _, result, _ = run(ok(body(caller_name=empty)), {"TWILIO_CALLER_NAME": "true"})
    assert result.complete
    assert not any(c.predicate is Predicate.HAS_NAME for c in result.claims)
    assert not any(e.kind is Kind.NAME for e in result.entities)


def test_caller_name_error_is_incomplete():
    failed = {"caller_name": None, "caller_type": None, "error_code": 60600}
    _, result, _ = run(ok(body(caller_name=failed)), {"TWILIO_CALLER_NAME": "true"})
    assert result.complete is False
    assert result.stats["caller_name_error"] == 60600
    # The carrier still came back, so it is still claimed.
    assert any(c.predicate is Predicate.HAS_CARRIER for c in result.claims)


def test_bad_key_is_incomplete_not_empty():
    _, result, _ = run(lambda: httpx.Response(401, json={"code": 20003, "message": "Authenticate"}))
    assert result.complete is False
    assert result.stats["status"] == 401
    assert result.claims == []
    assert any("401" in n for n in result.notes)


def test_not_found_is_a_clean_answer():
    _, result, _ = run(lambda: httpx.Response(404, json={"code": 20404}))
    assert result.complete
    assert result.claims == []
    assert result.stats["found"] is False


def test_invalid_number_is_a_clean_answer():
    _, result, _ = run(ok({"phone_number": NUMBER, "valid": False, "line_type_intelligence": None}))
    assert result.complete
    assert result.claims == []


def test_rate_limit_is_incomplete():
    _, result, calls = run(lambda: httpx.Response(429))
    assert result.complete is False
    assert result.stats["status"] == 429
    assert len(calls) == 1 + TwilioLookupSource.meta.retries


def test_line_type_error_is_incomplete():
    line = dict(LINE, carrier_name=None, type=None, error_code=60601)
    _, result, _ = run(ok(body(line_type_intelligence=line)))
    assert result.complete is False
    assert result.claims == []


def test_not_json_is_incomplete():
    _, result, _ = run(lambda: httpx.Response(200, text="<html>"))
    assert result.complete is False
