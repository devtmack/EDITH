"""HTTP surface: enough for an enricher, the CLI or a test to drive the engine.

Deliberately small. The interesting part of EDITH is the graph and the scoring,
not the transport, so this file is a thin adapter over the store and runner and
contains no logic of its own that a test would want to reach past.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .model import Kind, Status
from .profiles import build_profile, merge_entities
from .runner import RunConfig, RunReport, Runner
from .seeds import detect
from .sources.base import Source, describe
from .store.base import Store


class RunRequest(BaseModel):
    query: str
    kind: str = "auto"
    depth: int = 3
    budget: int = 500
    threshold: float = 0.55
    fresh: bool = False  # bypass the source cache
    background: bool = False  # return at once; poll GET /api/runs/{id}


class ConfirmRequest(BaseModel):
    state: str


class MergeRequest(BaseModel):
    entity_ids: list[str]
    label: str = ""


def _authorized(request: Request) -> bool:
    """Optional shared secret. Off unless EDITH_ENGINE_TOKEN is set.

    The engine binds loopback and, in compose, shares a private network with the UI. This
    is defence in depth for the day that assumption breaks — a misconfigured proxy, a
    sidecar, a container that should not be talking to it.
    """
    expected = os.getenv("EDITH_ENGINE_TOKEN", "")
    if not expected:
        return True
    sent = request.headers.get("authorization", "")
    return hmac.compare_digest(sent, f"Bearer {expected}")


def _edge_json(store: Store, claim) -> dict[str, object]:
    assessment = store.assess(claim.subject_id, claim.predicate.value, claim.target)
    return {
        "id": claim.id,
        "subject": claim.subject_id,
        "predicate": claim.predicate.value,
        "object": claim.object_id,
        "value": claim.value,
        "score": assessment.score,
        "label": assessment.label,
        "basis": claim.basis.value,
        "match": claim.match.value,
        "status": claim.status.value,
        "source": claim.source.id,
        "url": claim.source.url,
        "raw": claim.raw,
        "observations": claim.observations,
    }


def _entity_json(entity) -> dict[str, object]:
    return {
        "id": entity.id,
        "kind": entity.kind.value,
        "value": entity.value,
        "display": entity.display,
        "attrs": entity.attrs,
    }


def create_app(store: Store, sources: list[Source], *, http=None, region: str = "US") -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        store.fail_stale_runs()  # a restart cannot leave a run "running" forever
        yield

    app = FastAPI(
        title="EDITH engine", docs_url=None, redoc_url=None, openapi_url=None,
        lifespan=lifespan,
    )
    app.state.store = store
    app.state.tasks = set()

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        if request.url.path != "/healthz" and not _authorized(request):
            return JSONResponse({"error": "engine token required"}, status_code=401)
        return await call_next(request)

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/sources")
    def list_sources() -> dict[str, object]:
        return {"sources": describe(sources, dict(os.environ))}

    @app.post("/api/runs")
    async def start_run(body: RunRequest) -> dict[str, object]:
        try:
            seed = detect(body.query, kind=body.kind, region=region)
        except (ValueError, KeyError) as exc:
            raise HTTPException(400, f"cannot use that as a seed: {exc}") from None
        run_config = RunConfig(
            max_depth=body.depth,
            max_requests=body.budget,
            min_expand_score=body.threshold,
            use_cache=not body.fresh,
        )
        runner = Runner(store, sources, http=http, config=run_config, region=region)

        if body.background:
            run_id = uuid.uuid4().hex[:12]
            # Start the row before returning, so a poll straight away finds it.
            store.start_run(run_id, seed.id, run_config.__dict__)
            task = asyncio.create_task(runner.run(seed, run_id=run_id, started=True))
            app.state.tasks.add(task)
            task.add_done_callback(app.state.tasks.discard)
            return {"run_id": run_id, "status": "running", "seed_id": seed.id}

        report: RunReport = await runner.run(seed)
        body = report.as_dict()
        # Only what this run turned up, so an enricher can materialise exactly
        # that into a graph without re-reading the whole store.
        body["entities"] = [
            _entity_json(e) for i in report.entity_ids if (e := store.get_entity(i))
        ]
        body["edges"] = [
            _edge_json(store, c) for i in report.claim_ids if (c := store.get_claim(i))
        ]
        return body

    @app.get("/api/runs")
    def list_runs(limit: int = 50) -> dict[str, object]:
        return {"runs": store.list_runs(limit)}

    @app.get("/api/runs/{run_id}/events")
    def run_events(run_id: str) -> StreamingResponse:
        """Server-sent events: the run's state as it changes, so a UI need not poll.

        The stream ends when the run leaves 'running'. It reads the run row rather than
        hooking the runner, which keeps one source of truth for progress.
        """
        if not store.get_run(run_id):
            raise HTTPException(404, "no such run")

        async def events():
            while True:
                run = store.get_run(run_id)
                if run is None:
                    yield "event: error\ndata: {}\n\n"
                    return
                yield "data: " + json.dumps(
                    {"run_id": run_id, "status": run["status"], "report": run["report"]},
                    default=str,
                ) + "\n\n"
                if run["status"] != "running":
                    return
                await asyncio.sleep(0.5)

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"cache-control": "no-store", "x-accel-buffering": "no"},
        )

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, object]:
        run = store.get_run(run_id)
        if not run:
            raise HTTPException(404, "no such run")
        return run

    @app.get("/api/graph")
    def graph() -> dict[str, object]:
        entities = store.all_entities()
        return {
            "entities": [_entity_json(e) for e in entities],
            "edges": [_edge_json(store, c) for c in store.all_claims()],
        }

    @app.post("/api/claims/{claim_id}/confirm")
    def confirm(claim_id: str, body: ConfirmRequest) -> dict[str, object]:
        claim = store.get_claim(claim_id)
        if not claim:
            raise HTTPException(404, "no such claim")
        try:
            status = Status(body.state)
        except ValueError:
            raise HTTPException(400, "state must be unset, yes, no or maybe") from None
        store.set_status(claim_id, status)
        assessment = store.assess(claim.subject_id, claim.predicate.value, claim.target)
        return {
            "claim_id": claim_id,
            "status": status.value,
            "score": assessment.score,
            "label": assessment.label,
        }

    @app.get("/api/profiles/{entity_id}")
    def profile_view(entity_id: str) -> dict[str, object]:
        """Everything the graph supports about one entity, and a resolved card."""
        if not store.get_entity(entity_id):
            raise HTTPException(404, "no such entity")
        return build_profile(store, entity_id).as_dict()

    @app.post("/api/merge")
    def merge(body: MergeRequest) -> dict[str, object]:
        """Collapse identifiers into one person. Requires a human decision by design."""
        try:
            person = merge_entities(store, body.entity_ids, body.label)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return {
            "person_id": person.id,
            "label": person.display,
            "members": list(body.entity_ids),
            "card": build_profile(store, person.id).as_dict()["card"],
        }

    @app.delete("/api/entities/{entity_id}")
    def delete_entity(entity_id: str) -> dict[str, object]:
        """Forget a node and its claims. Irreversible, and deliberately explicit."""
        if not store.get_entity(entity_id):
            raise HTTPException(404, "no such entity")
        removed = store.delete_entity(entity_id)
        return {"deleted": entity_id, **removed}

    @app.get("/api/entities/{entity_id}")
    def entity_view(entity_id: str) -> dict[str, object]:
        entity = store.get_entity(entity_id)
        if not entity:
            raise HTTPException(404, "no such entity")
        claims = []
        for claim in store.claims_for(entity_id) + store.claims_about(entity_id):
            assessment = store.assess(claim.subject_id, claim.predicate.value, claim.target)
            claims.append(
                {
                    "id": claim.id,
                    "subject": claim.subject_id,
                    "predicate": claim.predicate.value,
                    "object": claim.object_id,
                    "value": claim.value,
                    "score": assessment.score,
                    "status": claim.status.value,
                    "source": claim.source.id,
                }
            )
        return {"entity": _entity_json(entity), "claims": claims}

    return app


__all__ = ["create_app", "Kind"]
