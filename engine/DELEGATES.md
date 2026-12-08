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
`dumpor.com`, `gramho.com`, `api.memory.lol`). Produce `engine/docs/research/C6-mirrors.md`:
domain → canonical platform (or "standalone") for the top ~100 ranked sites, one line of
justification each. Research only.

### E1 / E2 / E3 — email registration checks, 10 each · ~1h each · code

Add 10 verified rows to `CATALOG` in `engine/src/edith_engine/sources/email_checks.py`.
E1 takes sites A–F, E2 G–O, E3 P–Z; claim only your slice so two agents cannot collide.

Probe with `python engine/scripts/probe_check.py --url '<endpoint with {email}>'`: it calls
the endpoint with a random unregistered address and prints the answer, so the marker you
see becomes `absent_if`. Confirm `exists_if` with an address you know is registered there.
The existing rows for X/Twitter and Chess.com show the shape.

A row is data, not code:

```python
EmailCheck(
    name="Acme", domain="acme.com", method="register",
    url="https://acme.com/api/account/exists", verb="POST",
    json_body={"email": "{email}"},
    exists_if=("already registered",), absent_if=("create your account",),
)
```

Rules, because a wrong row is worse than no row:

- **Verify before committing.** Probe once with an address you know is registered and once
  with a random nonexistent one. Both must classify correctly; put the observed strings and
  status codes in your report.
- **Both markers or none.** `exists_if` must be a string only the registered answer
  contains, `absent_if` only the unregistered one. One-sided rows are scored lower and must
  be marked in `note`.
- `method="password_recovery"` only when the register flow tells you nothing, and say so:
  those can mail the account owner.
- Prefer JSON APIs over HTML; if you must match HTML, use a marker unique to the profile,
  never a generic word like "email" or "sign in".
- 10 rows per PR. Tests are not needed for rows (the framework is tested), but run the suite.

## Conventions, in one screen

- `Source` subclasses emit claims; they never score, retry, rate-limit or touch the store.
  `ctx.fetch` already does the last three.
- Set `basis` and `match` honestly: a display name is never `Match.EXACT`.
- `complete=False` means "couldn't check" (429, blocked, timeout) — never "not found".
- Tests: fake transport, a **fresh** `httpx.Response` per call, and
  `limiter=RateLimiter(per_minute=60000)` or the suite takes minutes.
- `docs/CATALOG.md` has cost, limits and legal notes per source. Read it before adding one.
