# Delegates — live task board

**Poll this file every minute. It is the queue.** The lead keeps it short by deleting a
task once it is merged; a growing file means the lead is behind, not that there is more to do.

## Protocol

1. Take only an **OPEN** task. Never start something under CLAIMED.
2. **Claim first:** OPEN → CLAIMED, add your name and UTC time. If you can push, commit *only
   this file*; if you cannot, say so in the chat and the lead marks it for you.
3. Branch off `engine/v2`. Offline tests must pass. No secrets, no merges.
4. **Done:** CLAIMED → DONE, with your name, UTC time, branch and test count. Do not merge.
   DONE means "waiting for the lead", not "shipped".
5. The lead reviews, merges, then **deletes** the entry.

Keep the shape of each line exactly: `- D<n> — <title> — <state> — <who> — <UTC> — <branch>`.

## OPEN

### C6 — mirror and canonical-platform taxonomy · ~1h · research, no repo

Maigret lists mirrors and monitoring front-ends as their own sites (`nitter.net`,
`dumpor.com`, `gramho.com`, `api.memory.lol`). An account found there is published under the
mirror's domain, which invents a platform that does not exist. Read
`engine/src/edith_engine/sources/maigret.py` and the Maigret site list, then produce
`engine/docs/research/C6-mirrors.md`: a table of domain → canonical platform (or "standalone"),
covering the top ~100 ranked sites, with a one-line justification each. Research only; the lead
decides how to apply it.

## CLAIMED

(none)

## DONE — awaiting lead review

(none)

## Conventions, in one screen

- `Source` subclasses emit claims; they never score, retry, rate-limit or touch the store.
  `ctx.fetch` already does the last three.
- Set `basis` and `match` honestly: a display name is never `Match.EXACT`.
- `complete=False` means "couldn't check" (429, blocked, timeout) — never "not found".
- Tests: fake transport, a **fresh** `httpx.Response` per call, and
  `limiter=RateLimiter(per_minute=60000)` or the suite takes minutes.
- `docs/CATALOG.md` has cost, limits and legal notes per source. Read it before adding one.
