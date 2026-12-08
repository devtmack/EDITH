"""Email registration checks as data, not code.

Each entry is a request to a site's own signup or reset flow plus the strings that prove
the address is registered. Adding coverage means adding a row to `CATALOG`, so the count
can grow in parallel batches without touching the runner.

The rules that keep this honest, and that a new entry must follow:

* `exists_if` is a string only the *registered* answer contains; `absent_if` only the
  *unregistered* answer does. With both, the classification is decidable (C1's 0.80 row).
  With only one, it is presence-only and scored lower.
* `method` is `register` or `password_recovery`. A recovery check can send the account
  owner a mail, so those are skipped unless `EDITH_EMAIL_CHECKS_RECOVERY=1`.
* A check that answers neither string is counted as `unknown`, never as "not registered".

Verify a new entry against a known-registered and a known-unregistered address before
committing it; an entry that cannot tell those apart is worse than no entry.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from urllib.parse import quote

from ..model import Basis, Entity, Kind, Match, Predicate
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult


@dataclass(frozen=True)
class EmailCheck:
    name: str
    domain: str
    method: str  # register | password_recovery
    url: str
    verb: str = "POST"
    json_body: dict | None = None
    form_body: dict | None = None
    headers: tuple[tuple[str, str], ...] = ()
    exists_if: tuple[str, ...] = ()
    absent_if: tuple[str, ...] = ()
    note: str = ""

    @property
    def has_both_markers(self) -> bool:
        return bool(self.exists_if) and bool(self.absent_if)

    @property
    def advertises(self) -> bool:
        """The site itself confirms existence, so the claim is platform-observed."""
        return self.has_both_markers


def _fill(value: object, email: str) -> object:
    if isinstance(value, str):
        # {email_q} is the URL-quoted form: a "+" in a local part means a space in a query.
        return value.replace("{email_q}", quote(email, safe="@")).replace("{email}", email)
    if isinstance(value, dict):
        return {k: _fill(v, email) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, email) for v in value]
    return value


def _contains(haystack: str, needles: tuple[str, ...]) -> bool:
    lowered = haystack.casefold()
    return any(n.casefold() in lowered for n in needles)


class EmailChecksSource(Source):
    """[email checks] Accounts registered to an address, one row per site."""

    meta = SourceMeta(
        name="email_checks",
        label="Email registration checks",
        accepts=frozenset({Kind.EMAIL}),
        produces=frozenset({Kind.ACCOUNT}),
        basis=Basis.PLATFORM,
        cost=Cost.QUOTA,
        rate=RateLimit(per_minute=120, concurrency=8),
        cache_ttl=3600,
        citation="one row per site in sources/email_checks.py",
    )

    def __init__(self, catalog: list[EmailCheck] | None = None, *, timeout: float = 12.0) -> None:
        self.catalog = list(CATALOG if catalog is None else catalog)
        self.timeout = timeout

    def enabled(self, env) -> tuple[bool, str]:
        if not self.catalog:
            return False, "no checks in the catalog yet"
        return True, ""

    def _allowed(self, check: EmailCheck, env) -> bool:
        if check.method != "password_recovery":
            return True
        return str(env.get("EDITH_EMAIL_CHECKS_RECOVERY", "")).strip().casefold() in (
            "1", "true", "yes", "on",
        )

    async def _one(self, check: EmailCheck, email: str, ctx: SourceContext):
        try:
            response = await asyncio.wait_for(
                ctx.fetch(
                    _fill(check.url, email),
                    method=check.verb,
                    json=_fill(check.json_body, email) if check.json_body else None,
                    data=_fill(check.form_body, email) if check.form_body else None,
                    headers=dict(check.headers) or None,
                ),
                self.timeout * 2,
            )
        except Exception as exc:
            return check, None, type(exc).__name__
        return check, response, None

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        email = subject.value
        checks = [c for c in self.catalog if self._allowed(c, ctx.secrets)]
        if not checks:
            return ctx.result(stats={"checks": 0})

        answers = await asyncio.gather(*(self._one(c, email, ctx) for c in checks))
        found = absent = unknown = errors = 0
        for check, response, error in answers:
            if response is None:
                errors += 1
                continue
            if response.status_code in (401, 403, 429, 999):
                unknown += 1
                continue
            body = response.text or ""
            if _contains(body, check.absent_if):
                absent += 1
                continue
            if not _contains(body, check.exists_if):
                unknown += 1
                continue
            try:
                account = ctx.entity(Kind.ACCOUNT, f"{check.domain}:{email}", site=check.name)
            except ValueError:
                continue
            ctx.claim(
                subject, Predicate.HAS_ACCOUNT, account,
                basis=Basis.PLATFORM if check.advertises else Basis.THIRD_PARTY,
                match=Match.EXACT,
                url=f"https://{check.domain}/",
                raw=f"{check.name}: {check.method} flow says this address is registered",
            )
            found += 1

        return ctx.result(
            stats={
                "checks": len(checks), "found": found, "absent": absent,
                "unknown": unknown, "errors": errors,
            },
        )


# One row per site. Add entries in batches, each verified against a known-registered
# and a known-unregistered address. Keep them alphabetical.
CATALOG: list[EmailCheck] = [
    EmailCheck(
        name="X (Twitter)",
        domain="x.com",
        method="register",
        url="https://api.twitter.com/i/users/email_available.json?email={email_q}",
        verb="GET",
        exists_if=('"taken":true',),
        absent_if=('"taken":false',),
        note="answers a plain boolean; verified unregistered 2026-12-08",
    ),
    EmailCheck(
        name="Chess.com",
        domain="chess.com",
        method="register",
        url="https://www.chess.com/callback/email/available?email={email_q}",
        verb="GET",
        exists_if=('"isEmailAvailable":false',),
        absent_if=('"isEmailAvailable":true',),
        note="an invalid address also answers false, but inputs are canonical addresses",
    ),
]
