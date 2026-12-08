"""The expansion runner: a priority BFS over the evidence graph.

One seed goes in. The runner asks every source that accepts the seed's kind, folds
the claims into the store, and then decides which newly discovered entities are
worth expanding — under hard budgets, a depth limit, and a human veto.

Three properties matter more than speed:

* **Bounded.** Requests, entities, depth and wall clock all have ceilings. An
  exhausted budget ends the run with a reason; it never tails off into infinity.
* **Explainable.** Every expansion writes a `run_steps` row: which entity, at what
  depth, which source, and how much was new. Any result can be traced back.
* **Deterministic.** Clock, sources and transport are injected, so a full run can
  be replayed in a test with no network and no wall clock.
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
import os
import time
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from .model import Claim, Entity, Kind, Match, Status
from .net import SafeClient
from .sources.base import Budget, BudgetExceeded, RateLimiter, Source, SourceContext, SourceResult
from .store.base import Store


@dataclass(frozen=True)
class RunConfig:
    max_depth: int = 3
    max_entities: int = 250
    max_requests: int = 2000
    max_seconds: float = 300.0
    min_expand_score: float = 0.55
    sources: tuple[str, ...] | None = None  # None = every registered source
    use_cache: bool = True


@dataclass
class RunReport:
    run_id: str
    seed_id: str
    status: str  # complete | budget | timeout | entities | error
    reason: str = ""
    expanded: list[str] = field(default_factory=list)
    entities: int = 0
    claims: int = 0
    requests: int = 0
    elapsed: float = 0.0
    errors: list[str] = field(default_factory=list)
    incomplete: list[str] = field(default_factory=list)  # "couldn't check", not "not found"
    entity_ids: list[str] = field(default_factory=list)  # what this run discovered
    claim_ids: list[str] = field(default_factory=list)
    suggestions: list[dict[str, str]] = field(default_factory=list)  # next searches, not evidence
    timings: dict[str, float] = field(default_factory=dict)  # seconds per source, for diagnosis

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


class Runner:
    def __init__(
        self,
        store: Store,
        sources: Iterable[Source],
        *,
        http: SafeClient | None = None,
        config: RunConfig | None = None,
        env: Mapping[str, str] | None = None,
        region: str = "US",
        clock=time.monotonic,
        now=lambda: datetime.now(timezone.utc),
    ) -> None:
        self.store = store
        self.sources = list(sources)
        self.http = http or SafeClient()
        self.config = config or RunConfig()
        self.env = env if env is not None else os.environ
        self.region = region
        self._clock = clock
        self._now = now
        self._limiters: dict[str, RateLimiter] = {}

    # --- helpers ----------------------------------------------------------
    def _enabled_sources(self) -> list[Source]:
        out = []
        for source in self.sources:
            if self.config.sources and source.meta.name not in self.config.sources:
                continue
            ok, _reason = source.enabled(self.env)
            if ok:
                out.append(source)
        return out

    def _is_anchor(self, entity_id: str) -> bool:
        """A human `yes` on any claim touching this entity makes it an anchor."""
        claims = self.store.claims_for(entity_id) + self.store.claims_about(entity_id)
        return any(c.status is Status.YES for c in claims)

    async def run(
        self, seed: Entity, *, run_id: str | None = None, started: bool = False
    ) -> RunReport:
        run_id = run_id or uuid.uuid4().hex[:12]
        seed = self.store.put_entity(seed)
        if not started:
            self.store.start_run(run_id, seed.id, asdict(self.config))
        budget = Budget(self.config.max_requests)
        sources = self._enabled_sources()
        self._limiters = {}  # one limiter per source for the whole run, not per entity
        self._steps = itertools.count(1)
        started = self._clock()
        report = RunReport(run_id=run_id, seed_id=seed.id, status="complete")
        report.entity_ids.append(seed.id)  # the seed is part of what the run "found"

        heap: list[tuple[float, int, int, str]] = []
        counter = itertools.count()
        visited: set[str] = set()

        def publish(entity_id: str, depth: int, priority: float) -> None:
            heapq.heappush(heap, (-priority, next(counter), depth, entity_id))

        publish(seed.id, 0, 1.0)

        try:
            while heap:
                if self._clock() - started > self.config.max_seconds:
                    report.status, report.reason = "timeout", "wall clock budget spent"
                    break
                if len(report.expanded) >= self.config.max_entities:
                    report.status, report.reason = "entities", "entity budget spent"
                    break

                _neg, _tie, depth, entity_id = heapq.heappop(heap)
                if entity_id in visited:
                    continue
                visited.add(entity_id)

                entity = self.store.get_entity(entity_id)
                if entity is None:
                    continue

                anchor = self._is_anchor(entity_id)
                # A name observed on a profile is not an identity: expanding it runs an
                # expensive name search over people who merely share it. Seed names and
                # human-confirmed names still expand; everything else is a suggestion.
                if entity.kind is Kind.NAME and entity_id != seed.id and not anchor:
                    continue
                if depth > self.config.max_depth and not anchor:
                    continue
                if depth > 0 and not anchor:
                    score, how = self._introduction(entity_id)
                    # A shared handle or a shared name is a candidate, not an identity
                    # (C5 findings 1 and 4): same rule the profile builder applies.
                    if how in (Match.HANDLE, Match.NAME):
                        continue
                    if score < self.config.min_expand_score:
                        continue

                report.expanded.append(entity_id)
                applicable = [s for s in sources if entity.kind in s.meta.accepts]

                # Independent sources run concurrently: a username search should cost the
                # slowest platform, not the sum of every platform. Budget, the per-source
                # limiter and the store are all safe under concurrency; the report is only
                # touched after the gather, in a fixed order.
                outcomes = await asyncio.gather(
                    *(self._execute(source, entity, budget) for source in applicable)
                )

                for source, result, error, exhausted, elapsed in outcomes:
                    if exhausted:
                        report.status, report.reason = "budget", "request budget spent"
                        report.requests = budget.used
                        return self._finish(report, started, budget)
                    if error is not None:
                        report.errors.append(error)
                        continue
                    if result is None:
                        continue
                    report.timings[source.meta.name] = round(
                        report.timings.get(source.meta.name, 0.0) + elapsed, 3
                    )

                    for suggestion in result.stats.get("suggestions") or []:
                        if isinstance(suggestion, dict) and suggestion not in report.suggestions:
                            report.suggestions.append(suggestion)

                    # A source that was blocked or rate-limited must never look like a
                    # source that found nothing.
                    if not result.complete:
                        detail = result.stats.get("status") or result.stats.get("reason") or ""
                        report.incomplete.append(f"{source.meta.name}: {detail}".strip(": "))

                    for e in result.entities:
                        self.store.put_entity(e)
                        if e.id not in report.entity_ids:
                            report.entity_ids.append(e.id)
                    for c in result.claims:
                        self.store.put_claim(c)
                        if c.id not in report.claim_ids:
                            report.claim_ids.append(c.id)

                    for c in result.claims:
                        if c.object_id and c.object_id != entity.id:
                            publish(c.object_id, depth + 1, self._claim_score(c))

                    self.store.step(
                        run_id, next(self._steps), entity.id, depth, source.meta.name,
                        len(result.claims), len(result.entities),
                    )
        except Exception as exc:  # pragma: no cover - defensive
            report.status, report.reason = "error", str(exc)

        return self._finish(report, started, budget)

    def _limiter_for(self, source: Source) -> RateLimiter:
        """Pacing must survive across entities; a fresh limiter per entity resets it."""
        limiter = self._limiters.get(source.meta.name)
        if limiter is None:
            limiter = RateLimiter(source.meta.rate.per_minute)
            self._limiters[source.meta.name] = limiter
        return limiter

    async def _execute(
        self, source: Source, entity: Entity, budget: Budget
    ) -> tuple[Source, SourceResult | None, str | None, bool, float]:
        """Run one source for one entity. Returns (source, result, error, budget_hit, seconds)."""
        started = self._clock()
        ctx = SourceContext(
            source=source.meta,
            http=self.http,
            budget=budget,
            secrets=self.env,
            region=self.region,
            now=self._now(),
            limiter=self._limiter_for(source),
        )
        cache_key = f"{source.meta.name}:{entity.kind.value}:{entity.value}"
        cached = (
            self.store.cache_get(cache_key)
            if self.config.use_cache and source.meta.cache_ttl
            else None
        )
        if cached is not None:
            result = SourceResult(
                entities=[Entity.model_validate(x) for x in cached.get("entities", [])],
                claims=[Claim.model_validate(x) for x in cached.get("claims", [])],
                stats=dict(cached.get("stats") or {}),
            )
            return source, result, None, False, round(self._clock() - started, 3)
        try:
            result = await source.run(entity, ctx)
        except BudgetExceeded:
            return source, None, None, True, round(self._clock() - started, 3)
        except Exception as exc:  # a source must not kill the run
            return source, None, f"{source.meta.name} on {entity.value}: {exc}", False, round(self._clock() - started, 3)
        if source.meta.cache_ttl and result.complete:
            self.store.cache_set(
                cache_key,
                {
                    "entities": [e.model_dump(mode="json") for e in result.entities],
                    "claims": [c.model_dump(mode="json") for c in result.claims],
                    "stats": result.stats,
                },
                source.meta.cache_ttl,
            )
        return source, result, None, False, round(self._clock() - started, 3)

    def _claim_score(self, claim: Claim) -> float:
        return self.store.assess(claim.subject_id, claim.predicate.value, claim.target).score

    def _introduction(self, entity_id: str) -> tuple[float, Match]:
        """The strongest incoming link: its score and how it was made."""
        best_score, best_match = 0.0, Match.EXACT
        for claim in self.store.claims_about(entity_id):
            score = self.store.assess(claim.subject_id, claim.predicate.value, claim.target).score
            if score > best_score:
                best_score, best_match = score, claim.match
        return best_score, best_match

    def _finish(self, report: RunReport, started: float, budget: Budget) -> RunReport:
        report.elapsed = round(self._clock() - started, 3)
        report.requests = budget.used
        report.entities = len(self.store.all_entities())
        report.claims = len(self.store.all_claims())
        self.store.finish_run(report.run_id, report.status, report.reason, report.as_dict())
        return report


__all__ = ["RunConfig", "RunReport", "Runner", "Kind"]
