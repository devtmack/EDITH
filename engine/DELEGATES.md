# Working on the EDITH engine

You are in `engine/`, the rebuilt backend. It is **not** the old `edith/` package at the repo
root — that one is the deployed engine being replaced. Build on this one.

## Where things actually are

Your plan's paths, translated:

| Plan says | Here |
|---|---|
| `sources/` | `engine/src/edith_engine/sources/` |
| `Basis` | `engine/src/edith_engine/model/claim.py` (`Basis`, `Match`, `Status`, `Predicate`) |
| `ARCHITECTURE.md` | `engine/ARCHITECTURE.md` |
| `docs/CATALOG.md` | `engine/docs/CATALOG.md` |
| `tests/test_sources_github.py` | `engine/tests/test_sources_github.py` |
| `docs/research/` | `engine/docs/research/` (C1 = Maigret confidence taxonomy) |

## The source contract, in one screen

```python
class Source(ABC):
    meta: SourceMeta          # name, label, accepts, produces, basis, cost, rate,
                              # cache_ttl, retries, backoff, requires, citation
    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult: ...
```

Inside `run`, you only ever:

```python
account = ctx.entity(Kind.ACCOUNT, "github.com:devtmack")      # a node
ctx.claim(subject, Predicate.HAS_ACCOUNT, account,             # an edge
          basis=Basis.PLATFORM, match=Match.EXACT, url="...", raw="proof")
ctx.claim(subject, Predicate.HAS_CARRIER, "Verizon")           # a literal fact
return ctx.result(stats={"found": True}, complete=True)
```

Rules that are not optional:

- **Do not score your own output.** You declare `basis` (`PLATFORM` / `SELF` / `THIRD_PARTY`
  / `INFERRED`) and `match` (`EXACT` / `HANDLE` / `NAME_PLACE` / `NAME`); the engine computes
  the number. A display name is never a `Match.EXACT`.
- **`complete=False` means "couldn't check"** (429, blocked, timeout) — not "not found".
  Set it whenever a partial failure could be mistaken for a negative answer.
- **Never write to the store, never retry, never rate-limit.** `ctx.fetch` / `ctx.fetch_json`
  already do all three centrally. Any source that needs its own fetch loop is a smell.
- **No network in tests.** Use the fake transport pattern in
  `engine/tests/test_sources_github.py`, hand back a **fresh** `httpx.Response` per call
  (retries re-read the body), and pass `limiter=RateLimiter(per_minute=60000)`.
- **Cache:** `cache_ttl` defaults to 3600. Set `0` for anything with a side effect (probes
  that could alert an account owner).

## Running the tests

Python 3.12. From `engine/`:

```bash
python3.12 -m pip install pydantic httpx phonenumbers pytest pytest-asyncio
PYTHONPATH=src python3.12 -m pytest
```

Expected: all green, in a couple of seconds. If a test takes 60 s, you forgot the fast
limiter — the real per-source rate limits are deliberately harsh.

## D1 / D2 / D3 pointers

- **D1 PGP.** Do **not** copy `edith/modules/email_pgp.py`; match its *behaviour* (three
  servers, 404 = no keys, one server failing does not fail the run) but emit claims:
  `PUBLISHED_KEY` to a `Kind.PGP_KEY`, plus `HAS_NAME`/`HAS_EMAIL` from the UIDs.
  Trust differs per server: `keys.openpgp.org` and Proton are `PLATFORM`, Ubuntu is
  `THIRD_PARTY`. Parsing: use HKP `op=index&options=mr`, not armored text.
- **D2 Website depth.** `engine/src/edith_engine/sources/website.py` already reads JSON-LD,
  `rel=me` and Open Graph. Add same-domain `/about`, `/contact`, `/team` crawling (max 3
  pages), `mailto:`/`tel:` extraction, and keep everything `Basis.SELF`. Tests with a page
  that has **no** JSON-LD — that is the real-world case (verified: `mackdesk.com` has none).
- **D3 Name → GitHub.** `Kind.NAME` subject, `PREDICATE.HAS_ACCOUNT` to a
  `github.com:<login>` account, `Match.NAME`, never above `possible`. Username guesses are
  **leads**, not claims: put them in `stats`, not in the graph.

## D4 (unclaimed) — the Maigret adapter

The biggest coverage win left: 15k sites behind one library. It is also where the old
engine lied, so the scoring is already written and tested:

`engine/src/edith_engine/sources/maigret_scoring.py`

```python
from .maigret_scoring import classify, judge

evidence = classify(
    hit.check_type,
    has_presence_markers=bool(site.get("presense_strs")),
    has_absence_markers=bool(site.get("absence_strs")),
    paired_controls=...,
    is_similar=hit.is_similar,
    blocked=hit.status in (403, 429),
    status=hit.http_status,
)
verdict = judge(evidence)
if verdict.is_positive:
    ctx.claim(subject, Predicate.HAS_ACCOUNT, account,
              basis=verdict.basis, match=verdict.match,
              reliability=verdict.weight, raw=evidence.value)
```

Rules: skip non-positive verdicts silently (they are leads, not hits); never link two
accounts from a handle match; no `Match.EXACT` for a shared handle; if a site's
configuration is unavailable, `classify` returns `NONE` and the hit is dropped rather than
guessed. `maigret` is not a dependency of the engine — import it lazily and disable the
source with a reason when it is absent.

## Reporting back

Files, test output, one real run if it touches the network, and anything in this file you
had to interpret. Do not merge; one branch per task.
