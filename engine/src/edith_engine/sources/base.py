"""The source contract.

A *source* is one way of learning something: Gravatar, a breach catalogue, a
personal website, a platform's signup form. Sources are the only place in EDITH
that talks to the outside world, and they are deliberately dumb: given one
subject entity, return claims. No graph, no persistence, no scheduling, no
recursion. The planner decides what to run and the store decides what to keep,
so a source can be tested with a fake HTTP transport and nothing else.
"""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum

from ..model import Basis, Claim, Entity, Kind, Match, Predicate, SourceRef
from ..net import SafeClient


class Cost(StrEnum):
    FREE = "free"  # no key, no money
    QUOTA = "quota"  # free but rate-limited / daily-capped
    PAID = "paid"  # costs money per call
    LOCAL = "local"  # no network at all


@dataclass(frozen=True)
class RateLimit:
    """Requests are spaced evenly; `concurrency` bounds in-flight calls."""

    per_minute: int = 60
    concurrency: int = 4

    @property
    def min_interval(self) -> float:
        return 60.0 / max(1, self.per_minute)


@dataclass(frozen=True)
class SourceMeta:
    name: str
    label: str
    accepts: frozenset[Kind]
    produces: frozenset[Kind]
    basis: Basis | None = Basis.THIRD_PARTY  # None for sources that assert nothing
    cost: Cost = Cost.FREE
    rate: RateLimit = RateLimit()
    reliability: float = 1.0
    requires: tuple[str, ...] = ()  # env vars that must be set for it to run
    citation: str = ""
    cache_ttl: int = 3600  # seconds; 0 disables, for anything with side effects
    retries: int = 2  # extra attempts on a transient status
    backoff: float = 0.5  # seconds, doubled per attempt

    @property
    def tier(self) -> int:
        """How deep in the expansion this source tends to point (planning hint)."""
        return 1


# Statuses that mean "the server had a moment", not "the answer is no".
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})


def retry_after_seconds(headers, default: float) -> float:
    """Honour Retry-After when a server sends one; clamp to something sane."""
    raw = str(headers.get("retry-after") or "").strip()
    try:
        return max(0.0, min(float(raw), 60.0))
    except ValueError:
        return default


class BudgetExceeded(Exception):
    """The investigation has spent its allowance."""


class Budget:
    """A hard ceiling on outbound requests for one investigation."""

    def __init__(self, max_requests: int = 2000) -> None:
        self.max_requests = max_requests
        self.used = 0
        self._lock = asyncio.Lock()

    @property
    def remaining(self) -> int:
        return max(0, self.max_requests - self.used)

    async def charge(self, n: int = 1) -> None:
        async with self._lock:
            if self.used + n > self.max_requests:
                raise BudgetExceeded(f"request budget of {self.max_requests} exhausted")
            self.used += n


class RateLimiter:
    """Spaces calls to one source evenly, across every task in the run."""

    def __init__(self, per_minute: int, clock=time.monotonic, sleep=asyncio.sleep) -> None:
        self._interval = 60.0 / max(1, per_minute)
        self._clock = clock
        self._sleep = sleep
        self._next = 0.0
        self._lock = asyncio.Lock()

    @property
    def interval(self) -> float:
        return self._interval

    async def acquire(self) -> None:
        async with self._lock:
            now = self._clock()
            wait = self._next - now
            self._next = max(now, self._next) + self._interval
        if wait > 0:
            await self._sleep(wait)


@dataclass
class SourceResult:
    entities: list[Entity] = field(default_factory=list)
    claims: list[Claim] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    stats: dict[str, object] = field(default_factory=dict)
    complete: bool = True  # False when a rate limit or outage cut the run short

    def merge(self, other: "SourceResult") -> None:
        self.entities.extend(other.entities)
        self.claims.extend(other.claims)
        self.notes.extend(other.notes)
        self.stats.update(other.stats)
        self.complete = self.complete and other.complete

    def deduped_entities(self) -> list[Entity]:
        seen: dict[str, Entity] = {}
        for e in self.entities:
            seen.setdefault(e.id, e)
        return list(seen.values())

    def deduped_claims(self) -> list[Claim]:
        seen: dict[str, Claim] = {}
        for c in self.claims:
            if c.id in seen:
                seen[c.id].corroborate(c)
            else:
                seen[c.id] = c
        return list(seen.values())


class SourceContext:
    """Everything a source is allowed to touch, handed to it explicitly."""

    def __init__(
        self,
        *,
        source: SourceMeta,
        http: SafeClient,
        budget: Budget | None = None,
        limiter: RateLimiter | None = None,
        secrets: Mapping[str, str] | None = None,
        region: str = "US",
        now: datetime | None = None,
        sleep=None,
    ) -> None:
        self.meta = source
        self.http = http
        self.budget = budget
        self.limiter = limiter or RateLimiter(source.rate.per_minute)
        self.secrets = secrets or {}
        self.region = region
        self.now = now or datetime.now(timezone.utc)
        self._sleep = sleep or asyncio.sleep
        self.entities: list[Entity] = []
        self._by_id: dict[str, Entity] = {}
        self._claims_by_id: dict[str, Claim] = {}
        self.claims: list[Claim] = []
        self.notes: list[str] = []
        self._in_flight = asyncio.Semaphore(max(1, source.rate.concurrency))

    @property
    def semaphore(self) -> asyncio.Semaphore:
        return self._in_flight

    async def fetch(self, url: str, *, method: str = "GET", json: object | None = None,
                    data: object | None = None, **kw: object):
        """A rate-limited, budgeted, SSRF-pinned GET, retried on transient statuses.

        Retrying lives here rather than in each source so that "429 is not an answer"
        is a property of the engine, not a habit some modules remember.
        """
        attempt = 0
        while True:
            await self.limiter.acquire()
            if self.budget is not None:
                await self.budget.charge()
            async with self._in_flight:
                response = await self.http.request(  # type: ignore[arg-type]
                    method, url, json=json, data=data, **kw
                )
            if response.status_code not in RETRY_STATUS or attempt >= self.meta.retries:
                return response
            delay = retry_after_seconds(
                response.headers, default=self.meta.backoff * (2**attempt)
            )
            await self._sleep(delay)
            attempt += 1

    async def fetch_json(self, url: str, **kw: object):
        response = await self.fetch(url, **kw)
        return response.json()

    def _register(self, entity: Entity) -> Entity:
        """One node per id, however many times a source mentions it."""
        if entity.id not in self._by_id:
            self._by_id[entity.id] = entity
            self.entities.append(entity)
        return self._by_id[entity.id]

    def entity(self, kind: Kind, raw: str, **attrs: object) -> Entity:
        return self._register(Entity(kind=kind, value=raw, attrs=dict(attrs), region=self.region))

    def claim(
        self,
        subject: Entity | str,
        predicate: Predicate,
        target: Entity | str,
        *,
        basis: Basis | None = None,
        match: Match | None = None,
        raw: str = "",
        url: str | None = None,
        reliability: float | None = None,
    ) -> Claim:
        subject_id = subject.id if isinstance(subject, Entity) else subject
        source = SourceRef(
            id=self.meta.name,
            url=url or "",
            reliability=self.meta.reliability if reliability is None else reliability,
            retrieved_at=self.now,
        )
        if isinstance(target, Entity):
            self._register(target)
            c = Claim(
                subject_id=subject_id,
                predicate=predicate,
                object_id=target.id,
                basis=basis or self.meta.basis or Basis.INFERRED,
                match=match or Match.EXACT,
                source=source,
                raw=raw,
            )
        else:
            c = Claim(
                subject_id=subject_id,
                predicate=predicate,
                value=target,
                basis=basis or self.meta.basis or Basis.INFERRED,
                match=match or Match.EXACT,
                source=source,
                raw=raw,
            )
        # One claim per (subject, predicate, target, source). A page that says
        # the same thing twice ("rel=me" and "sameAs") is one assertion.
        existing = self._claims_by_id.get(c.id)
        if existing is not None:
            existing.corroborate(c)
            return existing
        self._claims_by_id[c.id] = c
        self.claims.append(c)
        return c

    def note(self, message: str) -> None:
        self.notes.append(message)

    def result(self, *, complete: bool = True, stats: dict[str, object] | None = None) -> SourceResult:
        return SourceResult(
            entities=self.entities,
            claims=self.claims,
            notes=self.notes,
            stats=stats or {},
            complete=complete,
        )


class Source(ABC):
    """One external way of knowing something about a subject."""

    meta: SourceMeta

    def enabled(self, env: Mapping[str, str]) -> tuple[bool, str]:
        missing = [k for k in self.meta.requires if not env.get(k)]
        if missing:
            return False, "missing " + ", ".join(missing)
        return True, ""

    @abstractmethod
    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult: ...


def accepts(source: Source, kind: Kind) -> bool:
    return kind in source.meta.accepts


def describe(sources: Iterable[Source], env: Mapping[str, str] | None = None) -> list[dict[str, object]]:
    env = env or {}
    out = []
    for s in sources:
        ok, reason = s.enabled(env)
        out.append(
        {
            "name": s.meta.name,
            "label": s.meta.label,
            "accepts": sorted(k.value for k in s.meta.accepts),
            "produces": sorted(k.value for k in s.meta.produces),
            "cost": s.meta.cost.value,
            "basis": s.meta.basis.value if s.meta.basis else None,
            "requires": list(s.meta.requires),
            "on": ok,
            "reason": reason,
        })
    return out
