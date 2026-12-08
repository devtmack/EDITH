"""The email account checks: pacing, retries, failure reasons and site health."""

import httpx
import trio

from edith.config import Settings
from edith.db import Database
from edith.modules import email_holehe as eh
from edith.modules.email_holehe import Outcome, RunConfig


def _check(name, domain="x.example"):
    async def check(email, client, out):  # pragma: no cover - replaced by fake attempts
        out.append({"name": name, "domain": domain, "rateLimit": False, "exists": False})

    check.__name__ = name
    return check


def _run(checks, attempt, cfg=None, dead=frozenset()):
    async def no_sleep(_):
        pass

    async def main():
        return await eh.run_checks(checks, "a@b.example", cfg or RunConfig(retries=2, backoff=0),
                                   set(dead), attempt=attempt, sleep=no_sleep)

    return {o.name: o for o in trio.run(main)}


def test_classify_reasons():
    ok = {"rateLimit": False, "exists": True}
    assert eh.classify(ok, [("status", 200, False)], None) == ("found", "")
    assert eh.classify({"rateLimit": False, "exists": False}, [], None) == ("not_found", "")
    rl = {"rateLimit": True}
    assert eh.classify(rl, [("status", 200, False), ("status", 429, False)], None) == ("rate_limited", "HTTP 429")
    assert eh.classify(rl, [("status", 403, True)], None) == ("blocked", "bot challenge")
    assert eh.classify(rl, [("status", 503, False)], None) == ("blocked", "HTTP 503")
    assert eh.classify(rl, [("error", "ReadTimeout")], None) == ("timeout", "ReadTimeout")
    assert eh.classify(rl, [("error", "ConnectError")], None) == ("network", "ConnectError")
    assert eh.classify(rl, [("status", 404, False)], None) == ("broken", "HTTP 404")
    assert eh.classify(rl, [("status", 200, False)], None)[0] == "broken"
    assert eh.classify(None, [("status", 200, False)], IndexError("x")) == ("broken", "IndexError")
    assert eh.classify(None, [], trio.TooSlowError()) == ("timeout", "TooSlowError")


def test_retries_only_retryable_failures():
    calls = {"flaky": 0, "broken": 0, "fine": 0}

    async def attempt(check, email, cfg):
        name = check.__name__
        calls[name] += 1
        if name == "flaky" and calls[name] < 3:
            return {"rateLimit": True}, [("status", 429, False)], None
        if name == "broken":
            return {"rateLimit": True}, [("status", 200, False)], None
        return {"name": name, "rateLimit": False, "exists": name == "flaky"}, [("status", 200, False)], None

    res = _run([_check("flaky"), _check("broken"), _check("fine")], attempt)
    assert res["flaky"].status == "found" and res["flaky"].attempts == 3
    assert res["broken"].status == "broken" and res["broken"].attempts == 1
    assert res["fine"].status == "not_found" and res["fine"].attempts == 1


def test_gives_up_after_retries_and_skips_out_of_service_retries():
    async def attempt(check, email, cfg):
        return {"rateLimit": True}, [("status", 429, False)], None

    res = _run([_check("a"), _check("dead")], attempt, dead={"dead"})
    assert res["a"].attempts == 3 and res["a"].status == "rate_limited"
    assert res["dead"].attempts == 1


def test_concurrency_is_capped():
    state = {"now": 0, "peak": 0}

    async def attempt(check, email, cfg):
        state["now"] += 1
        state["peak"] = max(state["peak"], state["now"])
        await trio.sleep(0.01)
        state["now"] -= 1
        return {"rateLimit": False, "exists": False}, [], None

    _run([_check(f"s{i}") for i in range(20)], attempt, RunConfig(concurrency=3, retries=0))
    assert state["peak"] == 3


def test_real_attempt_traces_requests_and_sends_a_current_user_agent():
    seen = {}

    def handler(request):
        seen["ua"] = request.headers["user-agent"]
        return httpx.Response(429)

    async def check(email, client, out):
        try:
            r = await client.get("https://site.example/check")
            r.json()
            out.append({"name": "site", "rateLimit": False, "exists": True})
        except Exception:
            out.append({"name": "site", "rateLimit": True, "exists": False})

    cfg = RunConfig(transport=httpx.MockTransport(handler))
    result, trace, exc = trio.run(eh._attempt, check, "a@b.example", cfg)
    assert eh.classify(result, trace, exc) == ("rate_limited", "HTTP 429")
    assert "Chrome/41" not in seen["ua"] and seen["ua"] in eh.ALL_USER_AGENTS


def test_modernize_user_agents_replaces_holehes_lists():
    from holehe.localuseragent import ua

    eh.modernize_user_agents()
    assert ua["browsers"]["chrome"] == eh.USER_AGENTS["chrome"]
    assert ua["browsers"]["firefox"] == eh.USER_AGENTS["firefox"]
    assert set(ua["browsers"]["opera"]) <= set(eh.ALL_USER_AGENTS)


def test_domain_comes_from_the_holehe_module():
    from holehe.modules.shopping.amazon import amazon

    assert eh._domain_of(amazon) == "amazon.com"


def test_health_marks_sites_out_of_service_and_recovers():
    bad = [Outcome("dead", "dead.example", "network")]
    health = {}
    for _ in range(eh.OUT_OF_SERVICE_AFTER):
        health = eh.update_health(health, bad, now=1)
    assert eh.out_of_service(health) == {"dead"}
    health = eh.update_health(health, [Outcome("dead", "dead.example", "not_found")], now=2)
    assert eh.out_of_service(health) == set()


def test_summary_counts_answered_sites_and_reasons():
    outcomes = [
        Outcome("a", "a.example", "found", {"rateLimit": False, "exists": True, "phoneNumber": "+1***"}, 2),
        Outcome("b", "b.example", "not_found", attempts=1),
        Outcome("c", "c.example", "blocked", attempts=3, detail="HTTP 403"),
        Outcome("d", "d.example", "timeout", attempts=3),
        Outcome("gone", "gone.example", "network", attempts=1),
    ]
    res = eh.findings_from_results(outcomes, dead={"gone"})
    assert [f.site for f in res.findings] == ["a.example"]
    assert res.findings[0].summary == "recovery phone +1***"
    assert res.stats["failed"] == {"blocked": 1, "timeout": 1}
    assert res.stats["failed_sites"] == {"c.example": "blocked (HTTP 403)", "d.example": "timed out"}
    assert res.stats["out_of_service"] == ["gone.example"]
    assert res.stats["retried"] == 3
    assert res.message == (
        "Registered on 1 of 2 sites that answered; 2 could not be checked (1 blocked, 1 timed out); "
        "1 site checks out of service"
    )


def test_module_keeps_site_health_between_searches(tmp_path, monkeypatch):
    db = Database(str(tmp_path / "e.db"))
    monkeypatch.setattr(eh, "check_email", lambda q, s, h: [Outcome("dead", "dead.example", "network", attempts=1)])
    mod = eh.HoleheModule()
    for _ in range(eh.OUT_OF_SERVICE_AFTER):
        res = mod.run("a@b.example", Settings(), cache=db)
    assert res.stats["unknown"] == 1  # the third search still counted it
    res = mod.run("a@b.example", Settings(), cache=db)
    assert res.stats["unknown"] == 0 and res.stats["out_of_service"] == ["dead.example"]


def test_settings_read_pacing(monkeypatch):
    monkeypatch.setenv("EDITH_HOLEHE_CONCURRENCY", "4")
    monkeypatch.setenv("EDITH_HOLEHE_RETRIES", "0")
    s = Settings.from_env(env_file=None)
    assert (s.holehe_concurrency, s.holehe_retries, s.holehe_timeout) == (4, 0, 15)
    cfg = eh.run_config(s)
    assert cfg.concurrency == 4 and cfg.retries == 0
