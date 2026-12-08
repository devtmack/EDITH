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

### D5 — two more username platforms · ~1h · code

Files: `engine/src/edith_engine/sources/username_sweep.py`, `engine/tests/test_sources_username_sweep.py`.

Subclass `UsernamePlatform` (copy `DevToSource`). **Probe each candidate live first** with a real
handle and a fake one; add it only if the real one is a positive hit and the fake is a clean
negative. If it does not discriminate, say so and try another. Register it in
`default_sources()` in `cli.py`. Tests offline, using the fake-transport pattern.
Acceptance: 220+ tests pass; your report shows both probe results.

### D6 — Twilio Lookup · ~1.5h · code, no keys needed to test

New `engine/src/edith_engine/sources/twilio.py`. `accepts={Kind.PHONE}`, `Cost.PAID`,
`requires=("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN")` so it is off without keys.
`GET https://lookups.twilio.com/v2/PhoneNumbers/{e164}` with basic auth. Claims: `HAS_CARRIER`
(literal, `Basis.PLATFORM`); when `TWILIO_CALLER_NAME=true` and a name comes back, `HAS_NAME`
to a `Kind.NAME` entity with `Match.EXACT`. A 401 is reported as `complete=False`, never
swallowed. Tests mocked.

### D7 — operations runbook · ~1h · docs only

New `engine/docs/OPERATIONS.md`: putting the engine and the Flowsint stack on one VM from
`docker-compose.engine.yml` + `flowsint/docker-compose.prod.yml`, the env vars that matter
(`EDITH_ENGINE_TOKEN`, `EDITH_DB_PATH`, `GITHUB_TOKEN`, `EDITH_MAIGRET`), backing up and
restoring `/data`, rotating the engine token, upgrading, and the first three things to check
when the UI says the engine is unreachable. Read `ARCHITECTURE.md` and `UPSTREAM.md` first.

### C2 — legality and ToS review · ~1h · research, no repo needed

Read `engine/docs/CATALOG.md` and review every source the engine ships (Gravatar, GitHub,
GitLab, Hacker News, npm, dev.to, Keybase, Docker Hub, XposedOrNot, the three PGP keyservers,
website mining, Maigret). Output a table: source · ToS position · rate limits · personal-data
risk (GDPR/BIPA/state) · **go / go-with-caution / stop**. Flag anything that should not ship in
a US/EU product, and call out where the engine is a "people-search" use rather than a
permitted one. Deliverable: a markdown table, no code.

### C5 — red-team the confidence model · ~1h · research, no repo needed

Read `engine/ARCHITECTURE.md` §4, `engine/src/edith_engine/model/confidence.py`, and
`engine/docs/research/C1-maigret-confidence.md`. Find the cases where the numbers mislead —
e.g. one platform-observed handle at 0.63, two weak third-party hits outscoring a single
strong one, `no` marks that should propagate further. Give 5–8 worked examples with the
arithmetic, and a concrete proposed change for each. No code.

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
