# Flowsint adapter contract

For whoever is porting EDITH's lookups into Flowsint. Read this before writing another
enricher — it says what to call, what not to rebuild, and the three places where Flowsint's
data model forces a workaround.

## Division of labour

| Concern | Owner |
|---|---|
| Graph canvas, auth, investigations, vault, SSE, file storage | **Flowsint** (unchanged) |
| Lookup logic, canonical identity, confidence, corroboration, recursion, confirmation | **EDITH engine** (`edith-v2/`) |
| The button that runs a lookup on a node | **Flowsint enricher** (thin) |
| Migrating existing cases/people | whoever owns the migration |

The enricher's whole job is: take a typed node, ask the engine what it knows, and write the
answer back as nodes and edges. It must not contain OSINT logic, scoring or retries.

## Three facts about Flowsint that dictate the shape

1. **`MERGE` is on `nodeLabel`, not on your primary field** (`graph/repository.py:120`).
   Whatever `compute_label()` returns *is* the identity. `Individual` uses `full_name`, so
   `"John Doe"` / `"john doe"` / `"Doe, John"` are three nodes, and `SocialAccount`
   overwrites `display_name` with the label — a profile rename forks the node and orphans
   its edges.
2. **Relationship properties are dropped on read** (`graph/serializer.py:183`). The writer
   emits five fixed keys and the reader returns only `id/source/target/label`. You cannot
   store confidence, source or timestamp on an edge.
3. **Flows cannot loop.** `compute_flow_branches` refuses to revisit a node
   (`flows.py:418`), so "expand until nothing new appears" is not expressible as a flow.

## The engine contract

Engine base URL is `EDITH_ENGINE_URL` (default `http://127.0.0.1:8100`). Five endpoints:

```
GET  /healthz
GET  /api/sources                     what can run, and what it costs
POST /api/runs                        {query, kind, depth, budget, threshold}
GET  /api/runs/{run_id}               the audit record of a run
GET  /api/graph                       everything known so far
GET  /api/entities/{id}               one node and its claims
POST /api/claims/{claim_id}/confirm   {state: "yes"|"no"|"maybe"|"unset"}
```

`POST /api/runs` returns the report **plus the entities and edges that run discovered**:

```json
{
  "run_id": "6b449f54708b",
  "status": "complete",
  "entities": [{"id": "account_…", "kind": "account", "value": "github.com:devtmack",
                "display": "github.com:devtmack", "attrs": {"followers": 3}}],
  "edges": [{"id": "clm_…", "subject": "username_…", "predicate": "has_account",
             "object": "account_…", "score": 0.9, "label": "likely",
             "status": "unset", "source": "github_username",
             "url": "https://github.com/devtmack", "raw": "…"}]
}
```

Use `depth: 1` from an enricher — the click expands one hop and returns fast. Use a larger
depth only from a dedicated "investigate" action or a background task, never inside a
Celery enricher that a user is waiting on.

## Mapping engine kinds to Flowsint types

| Engine kind | Flowsint type | Note |
|---|---|---|
| `username` | `Username` | |
| `email` | `Email` | lowercase before constructing; `Email` does not normalise |
| `phone` | `Phone` | engine value is already E.164 |
| `account` | `SocialAccount` | value is `site:handle`; split on the first `:` |
| `name` | `Individual` | `full_name` only; do not stuff a bio here |
| `organization` | `Organization` | |
| `location` | `Location` | `Location` requires city+country; if the engine only has a string, keep it as a property, not a node |
| `avatar` | property on the account | there is no picture type |
| `url` | `Website` | |
| `breach` | `Breach` | metadata only |
| `person` | `Individual` | see the label warning below |

## Writing results back

```python
@flowsint_enricher
class EdithUsername(Enricher):
    InputType = Username
    OutputType = SocialAccount

    @classmethod
    def name(cls) -> str:
        return "edith_username"

    @classmethod
    def category(cls) -> str:
        return "Social"

    @classmethod
    def key(cls) -> str:
        return "value"

    async def scan(self, data):
        out = []
        for item in data:
            run = await edith_run(item.value, kind="username", depth=1)
            for e in run["entities"]:
                if e["kind"] != "account":
                    continue
                site, _, handle = e["value"].partition(":")
                out.append(
                    SocialAccount(
                        username=Username(value=handle),
                        platform=site,
                        profile_url=next(
                            (x["url"] for x in run["edges"]
                             if x["object"] == e["id"] and x["url"]), None),
                        # put the score and provenance where they survive:
                        confidence=next(
                            (x["score"] for x in run["edges"] if x["object"] == e["id"]), None),
                        source_module="edith_engine",
                        review_state="unset",
                    )
                )
        return out

    def postprocess(self, results, input_data):
        for account in results:
            self.create_node(account)
            for src in input_data:
                self.create_relationship(
                    src, account,
                    # provenance lives in the relationship *type*, because edge
                    # properties are discarded on read
                    f"HAS_ACCOUNT__{account.source_module}",
                )
        return results
```

## The workarounds, in order of importance

1. **Stable labels.** Put the canonical key in `nodeLabel`, not the display name. For
   accounts: `f"{platform}:{handle}"`; for people: `f"person:{engine_entity_id}"`. Subclass
   the Flowsint type and override `compute_label` — do not edit `flowsint-types` upstream.
   The UI will show the key; expose the pretty name as a separate property for the details
   panel. This is the one place where "looks nicer" and "does not corrupt the graph" are in
   direct conflict, and identity has to win.
2. **Confidence + review state on the node.** Both survive re-enrichment, because the writer
   uses `model_dump(exclude_unset=True)` and only `SET`s keys the enricher actually set:
   ```python
   confidence: Optional[float] = None
   confidence_label: Optional[str] = None
   review_state: Optional[Literal["unset", "yes", "no", "maybe"]] = None
   source_module: Optional[str] = None
   source_url: Optional[str] = None
   observed_at: Optional[str] = None
   ```
   Declare them on a `Person*` subtype so they round-trip, or write them through
   `PUT /api/sketches/{id}/nodes/edit` after the fact (that path flattens and `SET n += props`
   on the existing element).
3. **Recursion belongs in a task, not a flow.** Either ask the engine for `depth: N` in one
   call (it owns the BFS, budgets and cycle detection), or add a `run_expansion` Celery task
   that loops `frontier → engine run(depth=1) → new element ids → frontier` with a `visited`
   set and a max-depth. Do not try to encode the loop as flow edges.

## What not to reimplement

Everything in this list already exists in `edith-v2/` and was the source of the bugs the
port would otherwise reproduce:

- **Canonical identity** (`model/entity.py`) — `@DevtMack`, `github.com/devtmack` and
  `github:devtmack` are one node; `john`/`John` never merge.
- **Confidence** (`model/confidence.py`) — numeric, independence-aware, capped by evidence
  type. A one-line `confidence="high"` string cannot be ranked, thresholded or corroborated.
- **Corroboration** (`store.assess`) — two sources agreeing raises the score; one source
  repeating itself does not.
- **Human marks** — `yes` is absolute and makes the node an anchor, `no` persists so a
  re-run cannot resurrect it, `maybe` halves the weight.
- **Recursion** (`runner.py`) — priority BFS with depth, request, entity and wall-clock
  budgets.
- **SSRF guard** (`net.py`) — resolves DNS, refuses any non-public answer, pins the IP.
- **Rate limits** (`sources/base.py`) — per-source spacing and concurrency, enforced
  centrally.

If a ported enricher already duplicates one of these, the cheapest path is to replace its
body with an engine call and keep its class name, so the UI registration and any saved flows
survive.

## Decided: `nodeKey` for identity, `nodeLabel` for display

The open question below is settled — see `docs/reviews/PR18.md`, "Task D — decided".
`nodeKey` is the merge key, `nodeLabel` is the canvas text, and they are different fields.
Do this before any real investigation data exists; afterwards it needs a backfill.

## Open question for the UI owner

`nodeLabel` is both the identity key and the text drawn on the canvas. If the canvas must
show `Linus Torvalds` rather than `github.com:torvalds`, then a stable hidden id has to be
added to the node schema and the `MERGE` changed to use it — a change in `repository.py`,
not in an enricher. That is the only way to have both; anything else trades correctness for
appearance.
