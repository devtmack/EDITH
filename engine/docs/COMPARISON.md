# EDITH vs IntelBase

Written 2026-12-08 from IntelBase's own docs (`intelbase.is/docs`) and this engine. Where
they win, it says so. Numbers for EDITH are test-backed; theirs are their published claims.

| Capability | IntelBase | EDITH | Notes |
|---|---|---|---|
| Username sites checked | 620 | **2,012** (Maigret ranked top 2,000; 11,071 in the catalog) | `EDITH_MAIGRET_TOP` overrides. A deep run takes minutes and is cached. |
| Email registration checks | 240 | 121 (holehe) + 2 verified rows | Framework in `sources/email_checks.py`; coverage is now labour, not code. |
| Email → accounts | 240 live modules + profile data | 121 live + Gravatar/GitHub/PGP/breaches | They return more profile fields per site. |
| Username → email | **wins on certainty** — infostealer logs, combo lists, people-search | published (GitHub profile/commit, Maigret profile fields, personal-site `mailto:`) + **guessed-and-verified** mailboxes (`sources/email_guess.py`) | A guessed mailbox that exists is a lead (0.28), not a fact: Gravatar proves the mailbox exists, not that the handle's owner controls it. |
| Breach records | 40B+ records incl. contents | metadata only: which breach, date, data classes | HIBP/XON. No contents, ever. |
| Infostealer logs | yes | **never** | Hard constraint. |
| Licensed people-search | yes (`people_search`) | **connector built** (`sources/people_search.py`), off without `PDL_API_KEY` | PDL implemented against its documented v5 response; not yet run with a live key. |
| Confidence model | opaque 0–100 authenticity/exposure | per-claim basis + match + numeric score, all traceable | A `no` persists and suppresses; a `yes` is absolute. |
| Output shape | flat lookup report | graph + recursive pivots + person profiles | Human marks are first-class, not a UI toggle. |
| Self-hosted | no | yes | Your data stays on your box. |
| Price | subscription | free | Except optional paid sources you choose. |

## Where EDITH is actually behind

1. **Username → email.** Their route is stolen data. The lawful equivalent is a licensed
   broker, which is criterion 3 of the current goal.
2. **Profile parsing breadth.** They have hand-written modules for 620 sites; Maigret's
   parsers are thinner, so a hit there often means "account exists", not "here is the bio".
3. **Email-check count.** 121 vs 240 until the catalog fills.
4. **Polish.** Their dashboard is finished; ours depends on the UI deploy.

## What "better" has to mean

Not "more records". Better = every claim defensible, the graph showing how identities
connect, and the human able to overrule the machine and have that stick. That is the axis
this engine is built on, and it is the one a flat lookup report cannot match.


## Licensed people-search: what it costs and what it can actually do

Checked 2026-12-08:

| Provider | Free | Paid | Charged on |
|---|---|---|---|
| People Data Labs | 100 records/month | Pro from $98/mo (~350 credits); ~$0.20–0.28 per profile | successful match only |
| Whitepages Pro | 50 queries, 14 days | $0.15–0.35 per query by plan/volume | per query |

**The limitation that matters:** neither is a handle lookup. PDL keys on name, email, phone,
company, school, location or a LinkedIn URL; Whitepages keys on name, phone and address. So
the chain from a username is `account -> published name -> broker`, and a name match is
`Match.NAME` — 0.6 × 0.3 ≈ 0.18, a lead, not a fact.

That means a broker gets you a plausible email for *a* John Doe near a city. It does not
give you the email of `@johndoe` unless the profile already narrowed the name and place.
The honest comparison is that IntelBase's advantage on username→email is the stolen
corpus, not the broker.


## Measured live coverage (2026-12-08, home IP)

The check count is not the live count. Running the 121 holehe checks against one random
address through the engine:

```
elapsed 14s | checks 121 | answered 113 | rate-limited by the site 57 | found 0
```

So **56 of 121 gave a usable answer**, 57 were refused, 8 never answered. Plus the two
catalog rows, that is **58 usable checks**, not 123.

This is the real obstacle to "240 live": a row only counts if the site answers, and from a
datacenter IP (where the server will run) the refusal rate will be higher, not lower. Two
things follow:

- Quoting row counts as coverage is the same dishonesty as quoting hit counts without
  markers. The table above now separates them.
- Effective coverage depends on egress. `EDITH_PROXY` now routes requests through a proxy
  (and logs that this disables the SSRF pinning). That is the lever for raising the usable
  rate; more rows without it is a rounding error.


## OSINTsearch (osintsearch.org), inspected 2026-12-08

Their own pages: a fan-out checker over **1,098 endpoints** — 63 social, 30 creator, 32
developer, 14 gaming, 34 commerce, **925 "long tail"** — streamed as responses arrive, with
optional deep search that feeds discovered handles back in to a chosen depth.

The 925-endpoint long tail is a Sherlock/WhatsMyName-style site list: hardcoded URLs
checked by status code or marker strings. That is the same mechanism as Maigret's catalog,
which is 11,071 entries and 2,012 ranked.

| | OSINTsearch | EDITH |
|---|---|---|
| Endpoints | 1,098 | **2,012** ranked (11,071 catalog) |
| Scoring | none stated; cards + manual comparison | per-claim basis, match strength, numeric score |
| Streaming | yes (SSE while checks land) | **yes** — `GET /api/runs/{id}/events` streams state until the run finishes |
| Deep search | handle feedback to a depth | budgeted BFS with cycle detection and human anchors |
| Breach data | third-party providers | metadata only (HIBP/XON) |
| Honesty | "a research lead, not proof of identity" | same, enforced in the score |

They are the closest competitor on social coverage, and they say the same thing we do about
leads. Where they are ahead is streaming and polish. Where we are ahead is that a bare 2xx
is scored 0.08 rather than presented as a finding.
