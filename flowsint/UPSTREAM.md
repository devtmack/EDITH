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
| `flowsint-types/src/flowsint_types/person_osint.py` | `Person*` types. nodeLabel is a stable key (`platform:handle`, `email:…`, `person:<engine id>`), never a display name, because Flowsint merges nodes on nodeLabel. |
| `flowsint-enrichers/src/flowsint_enrichers/person_osint/` | `edith_username`, `edith_email`, `edith_phone`, `edith_name`: thin enrichers that call the engine's `POST /api/runs` (param `depth` 1 to 3) and write what it found. `_review.py` sends canvas marks back to the engine. |
| `flowsint-api/app/edith_guard.py` | Owner-only locks: Cloudflare Access check, sign-up closed, login throttle (5 in 300 s), 12 h sign-ins, AI chat off, no /docs, security headers. |
| `flowsint-api/app/edith_owner.py` | `python -m app.edith_owner you@example.com`: makes or resets the one login. |
| tests | `flowsint-types/tests/test_person_osint.py`, `flowsint-enrichers/tests/enrichers/test_person_osint.py`, `flowsint-api/tests/test_edith_guard.py` |

Edits to upstream files (kept small, each marked `EDITH patch`):

| File | Change |
|---|---|
| `flowsint-api/app/main.py` | installs `edith_guard` |
| `flowsint-api/app/api/routes/sketches.py` | node edit: rejects an unknown `review_state`, then confirms the node's engine claims in the background |
| `flowsint-types/src/flowsint_types/__init__.py` | imports the `Person*` types |
| `flowsint-core/src/flowsint_core/core/graph/serializer.py` | a node missing a required field is shown as stored instead of failing the whole sketch with a 500 |
| `flowsint-app/index.html` | title EDITH, no Google Fonts (nothing loads from third parties), noindex, no referrer |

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
