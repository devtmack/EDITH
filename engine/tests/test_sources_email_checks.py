import httpx
import pytest

from edith_engine.model import Basis, Entity, Kind, Match, Predicate
from edith_engine.net import PinnedTransport, SafeClient
from edith_engine.sources.base import RateLimiter, SourceContext
from edith_engine.sources.email_checks import EmailCheck, EmailChecksSource


def check(name, domain, **over):
    base = dict(
        name=name, domain=domain, method="register", url=f"https://{domain}/api",
        json_body={"email": "{email}"},
        exists_if=("is already registered",), absent_if=("create your account",),
    )
    base.update(over)
    return EmailCheck(**base)


def ctx_for(source, handler):
    async def resolver(host, port):
        return ["93.184.216.34"]

    http = SafeClient(transport=PinnedTransport(inner=httpx.MockTransport(handler), resolver=resolver))
    return SourceContext(source=source.meta, http=http, limiter=RateLimiter(per_minute=60000))


async def test_registered_absent_and_unknown_are_classified(monkeypatch):
    seen = {}

    def handler(request):
        host = request.headers.get("host", "")  # the pinned URL carries the IP, not the name
        seen[host] = request.content.decode()
        if host.startswith("registered.example"):
            return httpx.Response(200, text="this address is already registered")
        if host.startswith("absent.example"):
            return httpx.Response(200, text="create your account")
        return httpx.Response(200, text="something nobody predicted")

    source = EmailChecksSource([
        check("Registered", "registered.example"),
        check("Absent", "absent.example"),
        check("Weird", "weird.example"),
    ])
    result = await source.run(Entity(kind=Kind.EMAIL, value="a@b.co"), ctx_for(source, handler))

    accounts = [e.value for e in result.entities if e.kind is Kind.ACCOUNT]
    assert accounts == ["registered.example:a@b.co"]
    claim = next(c for c in result.claims if c.predicate is Predicate.HAS_ACCOUNT)
    assert claim.basis is Basis.PLATFORM and claim.match is Match.EXACT
    assert result.stats == {"checks": 3, "found": 1, "absent": 1, "unknown": 1, "errors": 0}
    assert "a@b.co" in seen["registered.example"], "the body is templated"


async def test_a_blocked_answer_is_unknown_not_absent():
    source = EmailChecksSource([check("Blocked", "blocked.example")])
    result = await source.run(
        Entity(kind=Kind.EMAIL, value="a@b.co"),
        ctx_for(source, lambda r: httpx.Response(429)),
    )
    assert result.claims == []
    assert result.stats["unknown"] == 1


async def test_a_throwing_check_is_counted_not_fatal():
    def handler(request):
        raise httpx.ConnectError("down")

    source = EmailChecksSource([check("Down", "down.example")])
    result = await source.run(Entity(kind=Kind.EMAIL, value="a@b.co"), ctx_for(source, handler))
    assert result.stats["errors"] == 1
    assert result.claims == []


async def test_recovery_checks_are_skipped_by_default():
    source = EmailChecksSource([
        check("Reg", "reg.example"),
        check("Recovery", "rec.example", method="password_recovery"),
    ])
    result = await source.run(
        Entity(kind=Kind.EMAIL, value="a@b.co"),
        ctx_for(source, lambda r: httpx.Response(200, text="create your account")),
    )
    assert result.stats["checks"] == 1, "the recovery flow is not run unless asked for"


async def test_an_empty_catalog_disables_the_source():
    ok, reason = EmailChecksSource([]).enabled({})
    assert ok is False and "catalog" in reason


async def test_the_two_verified_rows_classify_from_real_payload_shapes():
    """Both endpoints answer a boolean; the rows are pinned to those exact shapes."""
    from edith_engine.sources.email_checks import CATALOG

    def handler(request):
        host = request.headers.get("host", "")
        if host.startswith("api.twitter.com"):
            return httpx.Response(200, json={"valid": True, "msg": "Available!", "taken": False})
        return httpx.Response(200, json={"isEmailAvailable": True, "reason": "Email Available"})

    source = EmailChecksSource(list(CATALOG))
    result = await source.run(Entity(kind=Kind.EMAIL, value="a@b.co"), ctx_for(source, handler))

    assert result.stats["absent"] == 2, "both say available for an unregistered address"
    assert result.stats["found"] == 0

    def taken(request):
        host = request.headers.get("host", "")
        if host.startswith("api.twitter.com"):
            return httpx.Response(200, json={"valid": False, "msg": "Taken!", "taken": True})
        return httpx.Response(200, json={"isEmailAvailable": False, "reason": "Email Taken"})

    result = await EmailChecksSource(list(CATALOG)).run(
        Entity(kind=Kind.EMAIL, value="a@b.co"), ctx_for(source, taken)
    )
    assert result.stats["found"] == 2
    assert {e.value for e in result.entities if e.kind is Kind.ACCOUNT} == {
        "x.com:a@b.co", "chess.com:a@b.co",
    }
