# Flowsint in EDITH

`flowsint/` is [Flowsint](https://github.com/flowsint/flowsint) (Apache-2.0, see
`LICENSE` and `NOTICE`) at upstream commit `a07b664a8b58dfa8ef48fd4567e1a2cc93196f26`
(2026-12-07), without upstream's docs, CI and agent config. Flowsint is EDITH's UI and
graph; the EDITH engine (a separate service) owns lookups, identity, confidence and
recursion. Flowsint reaches it at `EDITH_ENGINE_URL` (default `http://127.0.0.1:8100`).

## EDITH's changes to upstream

New files (EDITH's own):

| File | What |
|---|---|
| `flowsint-types/src/flowsint_types/person_osint.py` | `Person*` types. `nodeKey` is a stable key (`platform:handle`, `email:…`, `person:<engine id>`) the graph merges on; `nodeLabel` is the human form the canvas draws ("Linus Torvalds", "Portland, OR"). Each carries the engine's provenance, including `primary_claim_id` (the best-scored claim, the only one a mark is sent to). |
| `flowsint-enrichers/src/flowsint_enrichers/person_osint/` | `edith_username`, `edith_email`, `edith_phone`, `edith_name`: thin enrichers that call the engine's `POST /api/runs` (param `depth` 1 to 3) and write what it found. `_review.py` sends a canvas mark to the node's primary claim only. |
| `flowsint-api/app/edith_guard.py` | Owner-only locks: Cloudflare Access check, sign-up closed, login throttle (5 in 300 s per address, 25 from all addresses), 12 h sign-ins, AI chat off, no /docs, security headers. |
| `flowsint-api/app/edith_owner.py` | `python -m app.edith_owner you@example.com`: makes or resets the one login. |
| tests | `flowsint-types/tests/test_person_osint.py`, `flowsint-enrichers/tests/enrichers/test_person_osint.py`, `flowsint-api/tests/test_edith_guard.py`, `flowsint-enrichers/tests/net.py` (skip when no DNS), `flowsint-enrichers/tests/fixtures/engine_run_username.json` (an engine answer; see its README) |

Edits to upstream files (kept small, each marked `EDITH patch`):

| File | Change |
|---|---|
| `flowsint-api/app/main.py` | installs `edith_guard` |
| `flowsint-api/app/api/routes/sketches.py` | node edit: rejects an unknown `review_state`, then sends the mark to the node's primary engine claim in the background |
| `flowsint-types/src/flowsint_types/__init__.py` | imports the `Person*` types |
| `flowsint-core/src/flowsint_core/core/graph/types.py` | `GraphNode.nodeKey` (optional; None means "same as nodeLabel") |
| `flowsint-core/src/flowsint_core/core/graph/serializer.py` | carries `nodeKey` (defaulting to the label) into the stored node, the relationship descriptor and the node read back (`node_key()`); a node missing a required field is shown as stored instead of failing the whole sketch with a 500, **and logged at warning level** so schema drift stays visible |
| `flowsint-core/src/flowsint_core/core/graph/repository.py` | `_build_node_query` merges on `{nodeKey, sketch_id}` (key computed in Python, never null) instead of `nodeLabel`; `_build_relationship_query` matches each end on `coalesce(nodeKey, nodeLabel)` so nodes stored without a key still link |
| `flowsint-core/tests/core/graph/test_graph_repository.py`, `test_graph_serializer.py` | expectations updated for `nodeKey`, plus tests for it |
| `flowsint-enrichers/tests/enrichers/test_tech_detect.py`, `tests/test_vault_integration.py` | four tests that resolve a real hostname through the SSRF guard skip when there is no DNS |
| `flowsint-app/index.html` | title EDITH, no Google Fonts (nothing loads from third parties), noindex, no referrer |

## Known limits (accepted)

- **nodeKey.** Upstream merges on `nodeLabel`; EDITH merges on `nodeKey`, so a label
  can change (a profile rename) without forking the node. A node stored before this
  patch, or made by Flowsint's node merge, has no `nodeKey`: relationships still find
  it (they fall back to the label), but the next enrichment that writes it creates a
  second node. No EDITH sketch existed when this went in.
- **Seed vs `Person*` duplicates.** Within one run the searched value is the node you
  launched from, not a copy. Across runs the same address can exist twice: as `Email`
  (a node you typed and enriched) and as `PersonEmail` (found from another search).
  The graph merges on type plus key, so two types can't share a node. Accepted for
  now; don't "fix" it by making `PersonEmail` key itself as the bare address.
- **Confidence** on a `Person*` node is the score of the best claim pointing at it,
  not a measure of how true the node is.
- **Schema drift.** A stored node that no longer fits its type is shown as stored and
  logged (`flowsint_core.core.graph.serializer`, warning). Watch that log after an
  upstream update.

## Settings EDITH adds

| Variable | Default | Meaning |
|---|---|---|
| `EDITH_ENGINE_URL` | `http://127.0.0.1:8100` | the engine; loopback or compose network only |
| `EDITH_ACCESS_TEAM_DOMAIN`, `EDITH_ACCESS_AUD` | empty (off) | Cloudflare Access app the API checks; set both or neither |
| `EDITH_ALLOW_REGISTER` | off | reopens sign-up; never in production |
| `EDITH_ALLOW_CHAT` | off | turns Flowsint's AI chat back on (sends sketch data to an outside model) |

## Updating from upstream

Copy the new upstream tree over this one, then re-apply the "Edits to upstream files"
above (search for `EDITH patch`) and run the tests in each package.
