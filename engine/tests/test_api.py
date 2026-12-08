import time

import httpx
import pytest
from fastapi.testclient import TestClient

from edith_engine.api import create_app
from edith_engine.model import Basis, Kind, Predicate
from edith_engine.sources.base import RateLimit, Source, SourceContext, SourceMeta
from edith_engine.store.sqlite import SqliteStore


class EmailToUsername(Source):
    meta = SourceMeta(
        name="email_to_username", label="demo",
        accepts=frozenset({Kind.EMAIL}), produces=frozenset({Kind.USERNAME}),
        basis=Basis.PLATFORM, rate=RateLimit(per_minute=6000),
    )

    async def run(self, subject, ctx):
        user = ctx.entity(Kind.USERNAME, "devtmack")
        ctx.claim(subject, Predicate.HAS_ACCOUNT, user)
        return ctx.result()


@pytest.fixture
def client():
    store = SqliteStore(":memory:")
    app = create_app(store, [EmailToUsername()])
    with TestClient(app) as c:
        yield c
    store.close()


def test_health_and_sources(client):
    assert client.get("/healthz").json() == {"ok": True}
    sources = client.get("/api/sources").json()["sources"]
    assert sources[0]["name"] == "email_to_username"
    assert sources[0]["accepts"] == ["email"]


def test_run_seed_then_read_the_graph(client):
    run = client.post("/api/runs", json={"query": "a@b.co"}).json()
    assert run["status"] == "complete"
    assert run["claims"] == 1

    graph = client.get("/api/graph").json()
    assert len(graph["entities"]) == 2
    edge = graph["edges"][0]
    assert edge["predicate"] == "has_account"
    assert edge["score"] == pytest.approx(0.9)
    assert edge["label"] == "likely"
    assert edge["source"] == "email_to_username"


def test_confirmation_changes_the_score(client):
    client.post("/api/runs", json={"query": "a@b.co"})
    edge = client.get("/api/graph").json()["edges"][0]

    out = client.post(f"/api/claims/{edge['id']}/confirm", json={"state": "no"}).json()
    assert out["status"] == "no"
    assert out["score"] == 0.0
    assert out["label"] == "rejected"

    out = client.post(f"/api/claims/{edge['id']}/confirm", json={"state": "yes"}).json()
    assert out["score"] == 1.0
    assert out["label"] == "confirmed"


def test_entity_view(client):
    client.post("/api/runs", json={"query": "a@b.co"})
    entity = client.get("/api/graph").json()["entities"][0]
    body = client.get(f"/api/entities/{entity['id']}").json()
    assert body["entity"]["id"] == entity["id"]
    assert body["claims"]


def test_unknowns_are_404_and_bad_state_is_400(client):
    assert client.get("/api/runs/nope").status_code == 404
    assert client.get("/api/entities/nope").status_code == 404
    assert client.post("/api/claims/nope/confirm", json={"state": "yes"}).status_code == 404

    client.post("/api/runs", json={"query": "a@b.co"})
    edge = client.get("/api/graph").json()["edges"][0]
    bad = client.post(f"/api/claims/{edge['id']}/confirm", json={"state": "perhaps"})
    assert bad.status_code == 400


def test_bad_seed_is_a_400_not_a_500(client):
    bad = client.post("/api/runs", json={"query": "   "})
    assert bad.status_code == 400


def test_run_returns_only_what_it_discovered(client):
    body = client.post("/api/runs", json={"query": "a@b.co"}).json()
    assert len(body["entities"]) == 2
    assert len(body["edges"]) == 1
    assert body["entities"][0]["kind"] == "email"
    assert body["edges"][0]["predicate"] == "has_account"


def test_profile_endpoint_returns_a_card(client):
    client.post("/api/runs", json={"query": "a@b.co"})
    seed = next(e for e in client.get("/api/graph").json()["entities"] if e["kind"] == "email")
    body = client.get(f"/api/profiles/{seed['id']}").json()
    assert body["anchor_id"] == seed["id"]
    assert "card" in body and "names" in body
    assert client.get("/api/profiles/nope").status_code == 404


def test_merge_endpoint_collapses_identifiers(client):
    client.post("/api/runs", json={"query": "a@b.co"})
    ids = [e["id"] for e in client.get("/api/graph").json()["entities"]]
    body = client.post("/api/merge", json={"entity_ids": ids, "label": "demo"}).json()
    assert body["person_id"].startswith("person_")
    assert body["label"] == "demo"
    assert client.get(f"/api/profiles/{body['person_id']}").status_code == 200

    assert client.post("/api/merge", json={"entity_ids": [ids[0]]}).status_code == 400


def test_engine_token_is_enforced_only_when_set(monkeypatch):
    store = SqliteStore(":memory:")
    app = create_app(store, [EmailToUsername()])

    monkeypatch.delenv("EDITH_ENGINE_TOKEN", raising=False)
    with TestClient(app) as c:
        assert c.get("/api/sources").status_code == 200

    monkeypatch.setenv("EDITH_ENGINE_TOKEN", "s3cret")
    with TestClient(app) as c:
        assert c.get("/api/sources").status_code == 401
        assert c.get("/healthz").status_code == 200
        assert c.get("/api/sources", headers={"authorization": "Bearer wrong"}).status_code == 401
        assert c.get("/api/sources", headers={"authorization": "Bearer s3cret"}).status_code == 200
    store.close()


def test_edges_explain_why_they_are_believed(client):
    client.post("/api/runs", json={"query": "a@b.co"})
    edge = client.get("/api/graph").json()["edges"][0]
    assert edge["basis"] == "platform_observed"
    assert edge["match"] == "exact"


def test_background_run_returns_at_once_and_completes(client):
    started = client.post("/api/runs", json={"query": "a@b.co", "background": True}).json()
    assert started["status"] == "running"

    for _ in range(100):
        run = client.get(f"/api/runs/{started['run_id']}").json()
        if run["status"] != "running":
            break
        time.sleep(0.02)
    assert run["status"] == "complete"
    assert run["report"]["claims"] == 1


def test_a_restart_does_not_leave_a_run_running_forever():
    store = SqliteStore(":memory:")
    store.start_run("orphan", "seed", {})
    app = create_app(store, [EmailToUsername()])
    with TestClient(app):
        pass  # startup reconciles
    assert store.get_run("orphan")["status"] == "error"
    store.close()


def test_run_history_is_listed(client):
    first = client.post("/api/runs", json={"query": "a@b.co"}).json()
    runs = client.get("/api/runs").json()["runs"]
    assert any(r["run_id"] == first["run_id"] for r in runs)
    assert all({"run_id", "status", "seed_id"} <= set(r) for r in runs)


def test_an_entity_can_be_forgotten(client):
    client.post("/api/runs", json={"query": "a@b.co"})
    graph = client.get("/api/graph").json()
    account = next(e for e in graph["entities"] if e["kind"] == "username")

    body = client.delete(f"/api/entities/{account['id']}").json()
    assert body["deleted"] == account["id"]
    assert body["claims"] >= 1
    assert client.get(f"/api/entities/{account['id']}").status_code == 404
    assert client.delete(f"/api/entities/{account['id']}").status_code == 404


def test_run_events_streams_the_final_state(client):
    body = client.post("/api/runs", json={"query": "a@b.co"}).json()
    with client.stream("GET", f"/api/runs/{body['run_id']}/events") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        first = next(response.iter_lines())
    assert first.startswith("data: ")
    assert '"status": "complete"' in first
    assert client.get("/api/runs/nope/events").status_code == 404
