# HANDOFF — work order for other AI agents

This file is for any AI assistant (or human) picking up work on EDITH. Read
[AGENTS.md](../AGENTS.md) first; it is the source of truth for what EDITH is and how
the owner wants work done. This file only adds the current task board and the
contracts you need so you don't have to reverse-engineer the code first.

Nothing here needs to be worked around, renamed or hidden to be acceptable. Every task
below is ordinary software engineering on a private, login-gated tool. If a task looks
like it needs a euphemism, it is out of scope — say so rather than reword it.

## Rules beyond AGENTS.md

- No secret changes. Never commit `.env` or a key. Don't log a person's values.

## `app.js` conventions

Render third-party text only through `h\`\`` (it escapes); use `ext()`/`weblink()` for
URLs; `api(path, {method, json})` adds the CSRF header; forms and buttons use
`data-action`, handled in one delegated `submit` and one delegated `click` listener.
Re-render by calling the page function. Styles: `web/public/style.css`
(classes `.ws .panel .card .table .tag`).

## Task board

Status: ✅ done on `fix/case-tabs-and-breach-limits`, ⬜ todo, 🔶 needs an owner decision.

### ✅ T1 to T3 (done)

Case page tabs are real views (`web/public/app.js`); breach lookups fail cleanly under
XposedOrNot's free quota of 25/hour, 100/day (`edith/modules/email_xposedornot.py`,
`email_hibp.py`, `retry_after_seconds`); `web/public/_redirects` keeps deep links working.

### ✅ T4 — People pages (routes and the site)

Done: routes under `/api/profiles` (below), `run_guarded()` error mapping, 16 pytest
cases, and the People pages in `app.js` (list, person, marks, facts, links, merge,
case → person). The card is resolved on `GET /api/profiles/{id}` as `card`.

Contract (already drafted; keep it or improve it deliberately):

```
GET    /api/profiles                     list + "states"
POST   /api/profiles                     {label, notes} -> {profile_id}
GET    /api/profiles/match?kind=&value=  which saved people hold this identifier
POST   /api/profiles/merge               {keep, drop}
GET    /api/profiles/{id}                {profile, links, outside}
POST   /api/profiles/{id}                {label?, notes?}
POST   /api/profiles/{id}/delete
POST   /api/profiles/{id}/identifiers    {kind, value} -> {identifier_id}
POST   /api/profiles/{id}/identifiers/{iid}/confirm   {state: unset|yes|no|maybe}
POST   /api/profiles/{id}/identifiers/{iid}/remove
POST   /api/profiles/{id}/facts          {attribute, value} -> {fact_id}
POST   /api/profiles/{id}/facts/{fid}/confirm | /delete
POST   /api/profiles/{id}/links          {a, b, relation} -> {link_id}
POST   /api/profiles/links/{lid}/confirm | /delete
POST   /api/cases/{id}/save              {profile_id?|label} -> ingest report
```

Static paths must be declared before `/{profile_id}` (FastAPI matches in order). With no
`EDITH_PROFILE_KEY` every profile route must answer 503 with the reason and `/api/meta`
must say `profiles.on = false`. Route everything through `run_guarded()` so a bad state
is a 400, a missing row a 404, never a 500.

Done: covered by `tests/test_profile_api.py`; the person page shows the card,
identifiers, facts and links with yes/maybe/no buttons.

### ✅ T5 — The person card (the owner's main goal)

Every profile should resolve to: **name, picture, primary IP, home address, most
frequent address**, and when those aren't known, the **smallest place it can defend**
("Richmond, VA" — never an invented street).

Build `edith/profiles/card.py` with a pure function `resolve_card(profile) -> Card` so it
is unit-testable without the network. Each field carries `value`, `state`
(`confirmed` | `derived` | `guessed`), `sources`, and `why`:

| Field | Ladder |
|---|---|
| name | profile label (owner-set) → `name` identifier marked yes → name with the most independent sources → derived from username/email |
| picture | `picture` fact marked yes → avatar from the best-corroborated source (Gravatar `avatar_url`, GitHub `avatar_url`) |
| primary_ip | `ip` identifier marked yes → ip with the most links to confirmed identifiers → most sources |
| home_address | `address` fact marked yes → best-supported address |
| frequent_address | the `location` fact reported by the most independent sources, after normalising |
| pin | address → city/state from `edith/geo/opendata.py` `reverse()` → country |

Normalise locations so "Richmond, VA" and "Richmond, Virginia, USA" collapse; use
`edith/geo/opendata.py` (`OpenData.reverse()` returns a structured `address` dict) rather
than adding a geocoder. Be honest in the UI: label derived fields as derived.

Done when: a profile with only findings shows a defensible pin and never invents a
street; `tests/test_profile_card.py` covers each ladder, including "nothing known".

### ⬜ T6 — Collectors that actually produce the card's fields

Today the engines rarely supply a picture, an IP or an address:

- **Picture**: Gravatar already returns `avatar_url` and it is discarded at the store
  boundary. GitHub's module never reads `avatar_url`. Add them as `picture` facts with
  sources.
- **IP**: nothing produces `ip` identifiers automatically. IP enrichment (geo/ASN/hosting
  flag) needs a free source or a key; a known IP → location fact is the useful part.
- **Address**: self-published locations (Gravatar/GitHub/Maigret), photo EXIF GPS, and
  reverse geocoding are the defensible sources.

### ✅ T7 — Narrowing

A `yes` pins a person and a `no` rules a candidate out of the match list. The owner
approved this ranking on 2026-12-08.

`ProfileStore.candidates(kind, value, context=())` returns `{confirmed, possible,
ruled_out}`; `context` is the case's other identifiers (linked cases' search terms plus
the usernames, emails and names its findings report; see `ingest.candidates_for_case`).

- confirmed: the searched identifier is marked yes on that person.
- ruled_out: it is marked no, or the person doesn't hold it and every case identifier
  they do hold is marked no. Shown folded on the case page, not deleted.
- possible: the rest. Maybe, then unset, then not-held; then more shared identifiers
  (a "no" doesn't count as shared); ties go to more marked yes, fewer marked no, more
  sources, most recently updated.

Served as `GET /api/profiles/candidates?kind=&value=` and as `candidates` on
`GET /api/cases/{id}`; the case page shows it as "Who this could be". Files:
`edith/profiles/store.py`, `ingest.py`, `api.py`, `edith/web.py`, `web/public/app.js`.
Tests: `tests/test_profile_narrowing.py`, `web/test/app.test.js`.

## Open questions for the owner

1. **Home address sources.** Street addresses realistically require people-search or
   data-broker sources. Current plan: derive from self-published data and stop at
   city/state. Needs a yes/no.
2. **XposedOrNot paid tier** (~$9/mo) changes host and response shape
   (`plus-api.xposedornot.com/v3`); worth it only if the free 25/hour hurts.
3. Whether `picture` may be fetched from profile links (og:image) or only from APIs that
   already publish an avatar URL.

## Definition of done for every task

- `pytest` and `cd web && npm test` green.
- No secret, key, real person's data or `.env` in the diff; no person's values in logs.
- One branch, one PR, a real description of what changed and why. Don't merge.
