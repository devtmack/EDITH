"""Which sites an email is registered on, with holehe (GPL-3.0).

holehe asks each site's sign-up or login form whether the email is taken. It
never logs in. Four of its checks (adobe, mail_ru, odnoklassniki, samsung) go
through a password-recovery flow, which can alert the account owner, so they
are off unless EDITH_HOLEHE_PASSWORD_RECOVERY=true.

holehe on its own fires all ~120 checks at once, sends 2015-era browser user
agents, and reports every error as "rate limited". From one server IP that
leaves most sites unanswered. EDITH runs the checks itself instead:

- a few at a time (EDITH_HOLEHE_CONCURRENCY), each with its own connection and
  cookies, so one IP does not burst ~120 requests in the same second;
- with current browser user agents in place of holehe's outdated list;
- every request is traced, so a failure gets a real reason: rate-limited (HTTP
  429), blocked (403/503, bot challenge), timeout, network, or broken (the
  site answered but holehe could not read it, which means the site changed);
- rate-limited, blocked, timeout and network failures are retried
  (EDITH_HOLEHE_RETRIES rounds) after an exponential backoff with jitter, at a
  lower concurrency each round;
- a site whose check has failed on every one of the last few searches is
  reported as out of service rather than counted against this search. It is
  still tried once each time, so it comes back as soon as it works.

A positive answer from the site itself is rated high. Failed checks are counted
as unknown, never as hits.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from . import Finding, Module, ModuleResult

PASSWORD_RECOVERY_CHECKS = ("adobe", "mail_ru", "odnoklassniki", "samsung")

# Failure reasons. The first four can clear up on a retry; "broken" cannot.
RETRYABLE = ("rate_limited", "blocked", "timeout", "network")
REASONS = RETRYABLE + ("broken",)
REASON_LABEL = {
    "rate_limited": "rate-limited",
    "blocked": "blocked",
    "timeout": "timed out",
    "network": "network error",
    "broken": "site changed",
}

HEALTH_KEY = "holehe:health:v1"
OUT_OF_SERVICE_AFTER = 3  # consecutive searches a site's check failed in

# Current desktop browsers (Chrome 158 and Firefox 160 stable, Safari 26;
# checked 2026-12-08). holehe ships Chrome 41 / Firefox 36-era strings, which
# bot filters block on sight.
USER_AGENTS = {
    "chrome": [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/158.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/158.0.0.0 Safari/537.36",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/158.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/157.0.0.0 Safari/537.36",
    ],
    "firefox": [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:160.0) Gecko/20100101 Firefox/160.0",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:160.0) Gecko/20100101 Firefox/160.0",
        "Mozilla/5.0 (X11; Linux x86_64; rv:160.0) Gecko/20100101 Firefox/160.0",
    ],
    "safari": [
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
        "Version/26.1 Safari/605.1.15",
    ],
}
ALL_USER_AGENTS = [u for group in USER_AGENTS.values() for u in group]

BROWSER_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def modernize_user_agents() -> None:
    """Swap holehe's outdated user-agent lists for current ones, in place.

    Every holehe module does `random.choice(ua["browsers"][...])` on the one
    shared dict, so replacing the lists' contents fixes all of them.
    """
    from holehe.localuseragent import ua

    for name, agents in ua["browsers"].items():
        agents[:] = USER_AGENTS.get(name, ALL_USER_AGENTS)


# ---------------------------------------------------------------- outcomes


@dataclass
class Outcome:
    name: str
    domain: str
    status: str  # found, not_found, or a failure reason from REASONS
    result: dict[str, Any] = field(default_factory=dict)
    attempts: int = 0
    detail: str = ""


def classify(result: dict[str, Any] | None, trace: list[tuple[str, Any]], exc: BaseException | None) -> tuple[str, str]:
    """Turn a check's result, its HTTP trace and any exception into (status, detail).

    trace holds ("status", code, headers-ish dict) and ("error", exception-type-name)
    entries, in request order.
    """
    if result is not None and not result.get("rateLimit") and exc is None:
        return ("found" if result.get("exists") else "not_found"), ""

    codes = [t[1] for t in trace if t[0] == "status"]
    errors = [t[1] for t in trace if t[0] == "error"]
    challenged = any(t[0] == "status" and t[2] for t in trace)

    if 429 in codes:
        return "rate_limited", "HTTP 429"
    if challenged:
        return "blocked", "bot challenge"
    blocked = [c for c in codes if c in (401, 403, 503)]
    if blocked:
        return "blocked", f"HTTP {blocked[-1]}"
    if exc is not None and _is_timeout(exc):
        return "timeout", type(exc).__name__
    if errors:
        last = errors[-1]
        return ("timeout" if "Timeout" in last else "network"), last
    if exc is not None and _is_network(exc):
        return "network", type(exc).__name__
    gone = [c for c in codes if c in (404, 410)]
    if gone:
        return "broken", f"HTTP {gone[-1]}"
    if exc is not None:
        return "broken", type(exc).__name__
    if not codes:
        return "network", "no response"
    return "broken", f"unreadable reply (HTTP {codes[-1]})"


def _is_timeout(exc: BaseException) -> bool:
    return "Timeout" in type(exc).__name__ or type(exc).__name__ in ("TooSlowError", "Cancelled")


def _is_network(exc: BaseException) -> bool:
    try:
        import httpx

        return isinstance(exc, httpx.TransportError)
    except ImportError:  # pragma: no cover
        return False


def _challenge(response) -> bool:
    """True when the reply is a bot-protection page rather than the site's answer."""
    h = response.headers
    if h.get("cf-mitigated") == "challenge":
        return True
    if response.status_code in (403, 429, 503) and (
        "captcha" in h.get("x-amzn-waf-action", "").lower()
        or h.get("x-datadome")
        or h.get("x-px-blocked")
    ):
        return True
    return False


# ---------------------------------------------------------------- running


@dataclass
class RunConfig:
    concurrency: int = 8
    retries: int = 2
    timeout: float = 15
    budget: float = 240  # seconds; no new retry round starts after this
    backoff: float = 2.0  # seconds; round k waits backoff * 2**(k-1) + jitter
    proxy: str | None = None
    transport: Any = None  # tests pass an httpx.MockTransport


def _domain_of(check: Callable) -> str:
    """The `domain = "..."` line each holehe module sets, else the check's name."""
    import inspect

    try:
        for line in inspect.getsource(check).splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key.strip() == "domain":
                return value.strip().strip("'\"")
    except (OSError, TypeError):
        pass
    return check.__name__


async def _attempt(check: Callable, email: str, cfg: RunConfig) -> tuple[dict | None, list, BaseException | None]:
    import httpx
    import trio

    trace: list[tuple] = []

    class TracingClient(httpx.AsyncClient):
        async def send(self, request, **kwargs):
            try:
                resp = await super().send(request, **kwargs)
            except Exception as e:
                trace.append(("error", type(e).__name__))
                raise
            trace.append(("status", resp.status_code, _challenge(resp)))
            return resp

    kwargs: dict[str, Any] = {
        "timeout": cfg.timeout,
        "headers": {"User-Agent": random.choice(ALL_USER_AGENTS), **BROWSER_HEADERS},
    }
    if cfg.proxy:
        kwargs["proxy"] = cfg.proxy
    if cfg.transport is not None:
        kwargs["transport"] = cfg.transport
    out: list[dict] = []
    exc: BaseException | None = None
    try:
        async with TracingClient(**kwargs) as client:
            # A check can make several requests; cap the whole thing.
            with trio.fail_after(cfg.timeout * 3):
                await check(email, client, out)
    except Exception as e:  # holehe modules raise on unexpected pages; trio.TooSlowError too
        exc = e
    return (out[-1] if out else None), trace, exc


async def run_checks(
    checks: list[Callable],
    email: str,
    cfg: RunConfig,
    out_of_service: set[str] = frozenset(),
    *,
    attempt=_attempt,
    sleep=None,
) -> list[Outcome]:
    """Run every check, then retry the retryable failures in slower rounds."""
    import trio

    sleep = sleep or trio.sleep
    started = time.monotonic()
    outcomes = {c.__name__: Outcome(c.__name__, _domain_of(c), "network") for c in checks}
    by_name = {c.__name__: c for c in checks}

    async def one(name: str, limiter, jitter: float) -> None:
        async with limiter:
            if jitter:
                await sleep(random.uniform(0, jitter))
            result, trace, exc = await attempt(by_name[name], email, cfg)
        o = outcomes[name]
        o.attempts += 1
        o.status, o.detail = classify(result, trace, exc)
        if result:
            o.result = result

    pending = list(outcomes)
    for round_no in range(cfg.retries + 1):
        if not pending:
            break
        if round_no:
            if time.monotonic() - started > cfg.budget:
                break
            await sleep(cfg.backoff * 2 ** (round_no - 1) + random.uniform(0, cfg.backoff))
        limiter = trio.CapacityLimiter(max(1, cfg.concurrency // (2**round_no)))
        jitter = 0.0 if round_no == 0 else 1.5
        async with trio.open_nursery() as nursery:
            for name in pending:
                nursery.start_soon(one, name, limiter, jitter)
        pending = [
            n for n, o in outcomes.items() if o.status in RETRYABLE and n not in out_of_service
        ]
    return sorted(outcomes.values(), key=lambda o: o.name)


# ---------------------------------------------------------------- health


def update_health(health: dict[str, Any], outcomes: list[Outcome], now: float | None = None) -> dict[str, Any]:
    """Count, per site, how many searches in a row its check has failed."""
    now = time.time() if now is None else now
    new = dict(health)
    for o in outcomes:
        h = dict(new.get(o.name) or {})
        if o.status in ("found", "not_found"):
            h = {"streak": 0, "last_ok": now}
        else:
            h["streak"] = int(h.get("streak", 0)) + 1
            h["reason"] = o.status
        new[o.name] = h
    return new


def out_of_service(health: dict[str, Any]) -> set[str]:
    return {n for n, h in health.items() if int((h or {}).get("streak", 0)) >= OUT_OF_SERVICE_AFTER}


# ---------------------------------------------------------------- findings


def _outcome_from_holehe(r: dict[str, Any]) -> Outcome:
    if r.get("rateLimit"):
        status = "rate_limited"
    else:
        status = "found" if r.get("exists") else "not_found"
    return Outcome(str(r.get("name", "")), str(r.get("domain") or r.get("name") or ""), status, r)


def findings_from_results(
    out: list[dict[str, Any]] | list[Outcome], dead: set[str] = frozenset()
) -> ModuleResult:
    outcomes = [o if isinstance(o, Outcome) else _outcome_from_holehe(o) for o in out]
    findings: list[Finding] = []
    counts: dict[str, Any] = {"checked": len(outcomes), "found": 0, "not_found": 0, "unknown": 0}
    failed: dict[str, int] = {}
    failed_sites: dict[str, str] = {}
    out_of_service_sites: list[str] = []
    retried = 0
    for o in sorted(outcomes, key=lambda x: x.name):
        if o.attempts > 1:
            retried += 1
        if o.status not in ("found", "not_found"):
            if o.name in dead:
                out_of_service_sites.append(o.domain or o.name)
                continue
            counts["unknown"] += 1
            failed[o.status] = failed.get(o.status, 0) + 1
            failed_sites[o.domain or o.name] = REASON_LABEL.get(o.status, o.status) + (
                f" ({o.detail})" if o.detail else ""
            )
            continue
        if o.status == "not_found":
            counts["not_found"] += 1
            continue
        counts["found"] += 1
        r = o.result
        domain = str(r.get("domain") or o.domain or o.name)
        extras = {
            k: r[k]
            for k in ("emailrecovery", "phoneNumber", "others")
            if r.get(k) not in (None, "", {}, [])
        }
        summary = []
        if "emailrecovery" in extras:
            summary.append(f"recovery email {extras['emailrecovery']}")
        if "phoneNumber" in extras:
            summary.append(f"recovery phone {extras['phoneNumber']}")
        findings.append(
            Finding(
                site=domain,
                url=f"https://{domain}" if domain else "",
                confidence="high",
                summary=", ".join(summary),
                data={"domain": domain.lower().removeprefix("www."), **extras},
            )
        )
    answered = counts["found"] + counts["not_found"]
    msg = f"Registered on {counts['found']} of {answered} sites that answered"
    if counts["unknown"]:
        parts = ", ".join(
            f"{failed[r]} {REASON_LABEL[r]}" for r in REASONS if failed.get(r)
        )
        msg += f"; {counts['unknown']} could not be checked ({parts})"
    if out_of_service_sites:
        msg += f"; {len(out_of_service_sites)} site checks out of service"
    if failed:
        counts["failed"] = failed
        counts["failed_sites"] = failed_sites
    if out_of_service_sites:
        counts["out_of_service"] = out_of_service_sites
    if retried:
        counts["retried"] = retried
    return ModuleResult(findings=findings, stats=counts, message=msg)


def _checks(include_recovery: bool) -> list[Callable]:
    from holehe.core import get_functions, import_submodules

    modules = import_submodules("holehe.modules")
    funcs = get_functions(modules)
    if include_recovery:
        return funcs
    return [f for f in funcs if f.__name__ not in PASSWORD_RECOVERY_CHECKS]


def run_config(settings) -> RunConfig:
    return RunConfig(
        concurrency=settings.holehe_concurrency,
        retries=settings.holehe_retries,
        timeout=settings.holehe_timeout,
        budget=settings.holehe_time_budget,
        proxy=settings.proxy,
    )


def check_email(query: str, settings, health: dict[str, Any] | None = None) -> list[Outcome]:
    import trio

    modernize_user_agents()
    checks = _checks(settings.holehe_password_recovery)
    dead = out_of_service(health or {})
    return trio.run(run_checks, checks, query, run_config(settings), dead)


class HoleheModule(Module):
    name = "holehe"
    label = "Accounts by email (holehe)"
    kinds = ("email",)
    description = "Asks ~120 sites' sign-up forms whether this email has an account."
    wants_cache = True

    def run(self, query: str, settings, cache=None) -> ModuleResult:
        health = (cache.cache_get(HEALTH_KEY, max_age=float("inf")) if cache is not None else None) or {}
        outcomes = check_email(query, settings, health)
        dead = out_of_service(health)
        if cache is not None:
            cache.cache_set(HEALTH_KEY, update_health(health, outcomes))
        return findings_from_results(outcomes, dead)
