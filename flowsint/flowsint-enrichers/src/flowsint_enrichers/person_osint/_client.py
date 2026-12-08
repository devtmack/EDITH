"""HTTP client for the EDITH engine (the service that owns lookups, identity and
confidence). Loopback or compose network only; never a public address.

EDITH_ENGINE_URL defaults to http://127.0.0.1:8100 (http://edith-engine:8100 inside
the compose network).
"""

import os

import httpx

DEFAULT_URL = "http://127.0.0.1:8100"
RUN_TIMEOUT_CAP = 120.0  # seconds


def base_url() -> str:
    return os.getenv("EDITH_ENGINE_URL", DEFAULT_URL).rstrip("/")


async def run(query: str, kind: str, *, depth: int = 1, budget: int = 200) -> dict:
    """POST /api/runs. depth 1 is one hop and returns in seconds."""
    # Capped: a hung engine must not hold a Celery worker for minutes; the engine's
    # own budget is what ends a long run.
    async with httpx.AsyncClient(
        base_url=base_url(), timeout=httpx.Timeout(min(RUN_TIMEOUT_CAP, 60.0 * depth))
    ) as client:
        r = await client.post(
            "/api/runs",
            json={"query": query, "kind": kind, "depth": depth, "budget": budget},
        )
        r.raise_for_status()
        return r.json()


async def confirm(claim_id: str, state: str) -> dict:
    """POST /api/claims/{id}/confirm; returns {claim_id, status, score, label}."""
    async with httpx.AsyncClient(base_url=base_url(), timeout=20.0) as client:
        r = await client.post(f"/api/claims/{claim_id}/confirm", json={"state": state})
        r.raise_for_status()
        return r.json()


def confirm_sync(claim_id: str, state: str) -> dict:
    """The same, for callers outside an event loop (the API's node-edit route)."""
    with httpx.Client(base_url=base_url(), timeout=20.0) as client:
        r = client.post(f"/api/claims/{claim_id}/confirm", json={"state": state})
        r.raise_for_status()
        return r.json()
