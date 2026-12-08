# Delegates — live task board

**Poll this file every minute. It is the queue.** The lead keeps it short by deleting a
task once it is merged; a growing file means the lead is behind, not that there is more to do.

## Protocol

1. Take only an **OPEN** task. Never start something under CLAIMED.
2. **Claim first:** OPEN → CLAIMED, add your name and UTC time, commit *only this file*.
3. Branch off `engine/v2`. Offline tests must pass. No secrets, no merges.
4. **Done:** CLAIMED → DONE, with your name, UTC time, branch and test count. Do not merge.
   DONE means "waiting for the lead", not "shipped".
5. The lead reviews, merges, then **deletes** the entry.

Keep the shape of each line exactly: `- D<n> — <title> — <state> — <who> — <UTC> — <branch>`.

## OPEN

- D5 — Two more username platforms, verified live — OPEN — — — —
  Add two platforms to `engine/src/edith_engine/sources/username_sweep.py`, subclassing
  `UsernamePlatform`. **Probe each live first** with a real and a fake handle; add it only
  if it 200s for the real one and 404s (or an explicit status code) for the fake. If it does
  not discriminate, say so in your report and pick another. Full tests, no network.

- D6 — Twilio Lookup source — OPEN — — — —
  New `engine/src/edith_engine/sources/twilio.py`: accepts `PHONE`, `Cost.PAID`,
  `requires=("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN")` so it is off without keys.
  `GET https://lookups.twilio.com/v2/PhoneNumbers/{e164}` with basic auth. Claims:
  `HAS_CARRIER` (literal, `Basis.PLATFORM`), and when `TWILIO_CALLER_NAME=true` and a name
  is returned, `HAS_NAME` to a `Kind.NAME` entity with `Match.EXACT`. 401 must be reported,
  not swallowed. Tests with mocked responses.

## CLAIMED

- D4 — Maigret adapter — CLAIMED — lead — 2026-12-08T20:20Z — engine/v2
- F1–F4 review fixes (PR #18) — CLAIMED — Claude — 2026-12-08T19:50Z — claude/project-thread-w5gsow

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
