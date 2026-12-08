# EDITH engine — architecture

Written 2026-12-08, after reading Flowsint's source and auditing the existing EDITH
backend. This is the design of record for the rebuild.

## 0. The decision

**The EDITH engine owns the evidence. Flowsint is a view of it.**

Flowsint already has a graph canvas, a job queue, a vault, auth and ~40 enrichers, so it
is tempting to make EDITH "just a pack of Flowsint enrichers". Its source says no, for
three reasons that are not fixable from a plugin:

1. **Node identity is the display label.** `MERGE (n:type {nodeLabel, sketch_id})`
   (`graph/repository.py:120`). `Individual.compute_label` uses `full_name`, so
   `"John Doe"` / `"john doe"` / `"Doe, John"` are three nodes. `SocialAccount` merges on
   `display_name` — a profile rename forks the node and orphans its edges. Identity in a
   people-finder cannot be a user-editable string.
2. **Edges cannot carry evidence.** `graph_edge_to_neo4j_dict` emits exactly five keys
   and `neo4j_dict_to_graph_edge` keeps only `id/source/target/label`
   (`graph/serializer.py:214`, `:183`). `GraphEdge.confidence_level` exists and the UI
   renders it, but nothing can ever write it. Who asserted an edge, how strongly, from
   where, and whether a human ruled on it — none of it survives.
3. **There is no recursion and no confirmation.** `compute_flow_branches` explicitly
   refuses to revisit a node (`flows.py:418`), there is no beat schedule and no
   on-graph-change trigger, and grep for confirm/review/annotation over core+api+enrichers
   returns nothing.

So: EDITH keeps a real evidence graph with stable ids, per-edge provenance, numeric
confidence and analyst confirmation. Flowsint renders it. Where Flowsint's model is lossy
we degrade to the least-bad encoding (see §9), and the engine stays the source of truth.

## 1. Shape

```
   seed (username | email | phone | name)
        │
        ▼
  ┌──────────────┐   claims    ┌──────────────┐   assessments   ┌────────────┐
  │   sources    │────────────▶│    engine     │────────────────▶│   store    │
  │ (dumb HTTP)  │             │ planner +     │                 │ entities,  │
  └──────────────┘             │ confidence    │◀────────────────│ claims,    │
        ▲                      └──────────────┘   frontier       │ queue      │
        │                             │                          └────────────┘
        └────────── expand ───────────┘                                │
                                                                       ▼
                                                          Flowsint graph / HTTP API
```

Three rules keep this honest:

- **Sources are dumb.** One subject in, claims out. No graph, no storage, no recursion. A
  source is testable with a fake transport and nothing else.
- **Leads are not evidence.** A guessed handle from a name, or a search link, is offered to
the analyst and never entered as a claim. The run report carries `suggestions` separately
from `entities`/`edges`, so the two can't be confused downstream.

**Confidence is computed centrally.** No source is allowed to declare its own output
  "high". It declares a *basis* (did the platform say it, did the subject say it, did a
  third party index say it, or did we infer it) and the engine combines.
- **Expansion is planned centrally.** What to search next is a scheduling decision, not a
  source's decision.

## 2. Identity

Every entity has a canonical value produced by a per-kind function, and an id derived
only from `(kind, canonical value)`. Re-running a source therefore never duplicates a
node, and "are these the same thing" is a hash comparison, not a guess.

| Kind | Canonical form | Example |
|---|---|---|
| username | lowercased, `@` and profile-URL stripped | `@DevtMack` → `devtmack` |
| email | lowercased, `mailto:` stripped | `Foo@Bar.COM` → `foo@bar.com` |
| phone | E.164 via libphonenumber | `(650) 253-0000` → `+16502530000` |
| name | NFKC, whitespace collapsed, casefolded | `  John   DOE ` → `john doe` |
| account | `site:handle` | `https://github.com/DevtMack` → `github.com:devtmack` |
| url | scheme/host lowercased, `www.` dropped, tracking params dropped | — |
| domain / ip / pgp_key / breach / location / organization / avatar | see `model/entity.py` | — |

**A shared handle is a candidate, not an identity.** The same username on two sites is
evidence that two accounts *exist*, not that one human owns both. Handle-strength links are
shown and can be expanded only after a human confirms them; exact identifiers (email, phone,
PGP fingerprint) are what may unify accounts automatically. See
`docs/research/C1-maigret-confidence.md`.

**"Same person" is asserted, never assumed.** A `SAME_AS` claim between two identifiers
is evidence with a source and a score, exactly like any other fact. The old backend
inferred identity from the *case tree* — everything searched under one parent case shared
an identifier pool — which is why searching "Mack" pulled unrelated people into one
profile. That inference is gone.

## 3. Evidence: claims

A claim is `(subject, predicate, target, basis, source, status)`. The graph is a view of
claims. Predicates are a small closed set (`model/claim.py`), deliberately one-directional
verbs: `SAME_AS`, `HAS_ACCOUNT`, `HAS_EMAIL`, `HAS_PHONE`, `HAS_AVATAR`, `HAS_LOCATION`,
`LOCATED_IN`, `WORKS_AT`, `STUDIES_AT`, `OWNS_DOMAIN`, `PUBLISHED_KEY`,
`APPEARED_IN_BREACH`, `REGISTERED_ON`, `MENTIONED_IN`, `LINKED_FROM`, …

Each claim keeps `raw` — the snippet or JSON that proves it — so any conclusion can be
traced back to bytes. Claim ids are content-addressed on
`(subject, predicate, target, source id)`, so the same source re-asserting the same fact
updates `observations`/`last_seen` instead of creating a duplicate.

## 4. Confidence

Numeric, bounded, explainable. Five bases, each with a base weight and a ceiling:

| Basis | Weight | Ceiling | Meaning |
|---|---|---|---|
| `human_confirmed` | 1.00 | 1.00 | an analyst said yes |
| `platform_observed` | 0.90 | 0.90 | the platform itself asserts it |
| `self_published` | 0.72 | 0.85 | the subject said it about themselves |
| `third_party_index` | 0.60 | 0.75 | a third party asserts it |
| `inferred` | 0.40 | 0.60 | we worked it out |

Combination is a **noisy-OR over independent sources**: claims are grouped by source id
first (three fields of one Gravatar profile are one source, not three), then
`1 - Π(1 - wᵢ)`, then capped by the strongest basis present, with `+0.10` for two or more
independent sources up to `0.95`. A human `yes` is absolute; a human `no` removes that
claim from the pool entirely.

A third multiplier applies only to **identity-linking** claims: *how* the link was made.
`exact` (same email, E.164, PGP fingerprint, avatar hash) 1.00; `handle` (same handle, or a
link the subject published) 0.70; `name_place` 0.45; `name` alone 0.30. So a perfectly
reliable source asserting "a person named John Doe has this account" scores 0.27, not 0.90 —
which is the difference between a corroboration engine and a name-collision generator.

This replaces a three-value string (`low`/`medium`/`high`) that could not order two
`high` findings, could not be thresholded, and whose "corroboration" was *domain-level* —
so "this email has a GitHub account" plus "this email has a *different* GitHub account"
counted as agreement.

## 5. Expansion

A run is a priority BFS from a seed, not a fixed pipeline and not a user-clicked chain.

- **Frontier:** entities discovered but not yet expanded, ordered by
  `expected_gain / cost` — gain from kind and confidence, cost from the source tier.
- **Gates before an entity expands:** already visited (canonical id), depth `< max_depth`,
  budget remains, and the confidence of the claim that introduced it clears the
  threshold — or a human confirmed it, which overrides every gate.
- **Budgets are hard:** max requests, max wall clock, max entities, per-source rate and
  concurrency. Exhaustion ends the run cleanly with a reason, never an infinite tail.
- **Cycles** are impossible by construction: the visited set is keyed on canonical entity
  ids, and claims are idempotent.
- **Determinism:** the clock, the transport and the source list are injectable, so a whole
  expansion can be replayed in a test with no network.

## 6. Human in the loop

The analyst is the strongest signal in the system, so confirmation is not a UI flag — it
changes propagation:

| Mark | Effect |
|---|---|
| **yes** | score 1.0; the entity becomes an **anchor** and expands at maximum priority regardless of depth or score threshold; corroborates every claim on it |
| **no** | claim excluded from the score; entity is never expanded; the rejection is *persisted*, so a later re-run cannot resurrect it |
| **maybe** | claim still counts at half weight; entity expands at low priority |

Confirmations are keyed by claim fingerprint, so they survive re-runs and re-ingestion.

## 7. Storage

SQLite for a single analyst, Postgres when it runs on the VM. Same schema:

```
entities(id PK, kind, value, display, attrs JSON, first_seen, last_seen)
claims(id PK, subject_id, predicate, object_id, value, basis, source_id, source_url,
       raw, status, score, first_seen, last_seen, observations)
runs(id PK, seed_id, status, budget, params JSON, started_at, finished_at, reason)
queue(run_id, entity_id, depth, priority, parent_claim_id, state)
```

The old schema's load-bearing problem was that every finding lived in one
`findings.data` JSON blob, so the profile was rebuilt by parsing every finding on every
page load. Entities and claims are first-class rows here.

## 8. Sources (v1)

Grouped by what they accept; each declares basis, cost and rate honestly.

| Accepts | Source | Basis | Cost |
|---|---|---|---|
| username | Maigret-style sweep (top N sites) | third-party / platform | free |
| username | account → profile page enrichment (bio, avatar, links) | self-published | free |
| email | Gravatar v3 profile | platform | free |
| email | GitHub commit-email linkage | platform | free |
| email | holehe-style signup probes | platform | free |
| email | PGP keyservers (`keys.openpgp.org` = platform, `keyserver.ubuntu.com` = third-party) | mixed | free |
| email | breach *metadata* (XposedOrNot, HIBP) | third-party | free / paid |
| phone | libphonenumber (offline) | platform | local |
| phone | Twilio Lookup: carrier + CNAM | platform | paid |
| name | GitHub user search | third-party | free |
| name | username permutations as *candidates*, never evidence | inferred | local |
| any | website/JSON-LD + repo-metadata mining (own domain, about page, `sameAs`) | self-published | free |

**Photo work is removed from this engine, not deferred.** Image tooling is being handled
separately, so there is no `image` kind here, no EXIF/GPS reader, no GeoCLIP, no
visual-geolocation agent and no reverse-image search. The old `edith/geo/` tree (~2,000
LOC) is not ported at all.

Avatars stay, and are a different job: a profile-picture URL or its perceptual hash is an
*identifier* that can link two accounts, which is people-graph work, not "where was this
photo taken" work.

## 9. Flowsint adapter

The engine is the truth; the adapter materialises it into Flowsint so the canvas works.

| Engine | Flowsint | Mitigation for its defects |
|---|---|---|
| entity | node, `nodeLabel` = stable key | use the engine id, never a display name, as the label |
| claim | edge `REL` | encode provenance in the **relationship type** (`HAS_EMAIL__gravatar`) because edge properties are dropped on read |
| basis + score | `nodeProperties.confidence`, `source_module`, `observed_at`, `raw` | `extra="allow"` round-trips these through `SET n += $props` |
| status | `nodeProperties.review_state` | survives re-enrichment; safe because the writer only sets keys it knows |
| expansion | `run_expansion` Celery task | frontier loop outside `Enricher`; `compute_flow_branches` cannot express cycles |

The adapter never lets Flowsint's MERGE decide identity: this is why the engine keeps its
own ids and the adapter writes them as labels. The concrete contract — endpoints, kind
mapping, enricher skeleton and the three workarounds — is in
[`docs/FLOWSINT-ADAPTER.md`](docs/FLOWSINT-ADAPTER.md), written so a ported enricher can
consume the engine instead of reimplementing its scoring.

## 10. What this build will not do

Not moralising — these are the things that make a tool illegal or useless, and they are
engineering constraints:

- **No authentication bypass.** Nothing behind a login, no credential stuffing, no
  private-page scraping that defeats an access control. Public endpoints only.
- **No credential material.** Breach work returns *which breaches and which data classes*
  — never passwords, hashes, cookies or stealer-log contents.
- **Rate limits are respected, per source**, and the limiter is not a suggestion.
- **Provenance is mandatory.** A fact without a source cannot enter the graph, which also
  means a fact cannot be invented by an over-eager model.

## 11. Phases

1. **Core model** (done): kinds, canonicalization, claims, confidence, SSRF-pinned HTTP,
   source contract.
2. **Store + planner + runner**: SQLite graph, BFS with budgets and anchors, replayable
   runs, tests.
3. **Sources** (in progress): Gravatar, libphonenumber, GitHub (email + username),
   GitLab, Reddit, Hacker News and npm are in. Next: breach metadata (XposedOrNot), PGP
   keyservers, website/JSON-LD mining, and a Maigret adapter whose check type sets the
   confidence rather than trusting a status code.
4. **API** (done): runs, graph export, confirm, source list.
5. **Person merge** (done): two identifiers become one person only through a
   `human_confirmed` SAME_AS claim, so the union is evidence and is reversible.
6. **Profiles** (done): `profiles.py` gathers facts over identity edges above a link
   threshold and resolves a card; the threshold is what stops name collisions merging people.
7. **Flowsint adapter**: the contract is written; the pack is delegated and follows once the
   Flowsint tree and branch are fixed.
