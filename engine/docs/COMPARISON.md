# EDITH vs IntelBase

Written 2026-12-08 from IntelBase's own docs (`intelbase.is/docs`) and this engine. Where
they win, it says so. Numbers for EDITH are test-backed; theirs are their published claims.

| Capability | IntelBase | EDITH | Notes |
|---|---|---|---|
| Username sites checked | 620 | **1,016** (Maigret ranked top 1,000; 11,071 in the catalog) | `EDITH_MAIGRET_TOP` overrides. Deep run takes minutes. |
| Email registration checks | 240 | 121 (holehe) + a data-driven catalog at 0 | Framework in `sources/email_checks.py`; coverage is now labour, not code. |
| Email → accounts | 240 live modules + profile data | 121 live + Gravatar/GitHub/PGP/breaches | They return more profile fields per site. |
| Username → email | **wins** — via infostealer logs, combo lists, people-search | published-only: GitHub profile/commit, Maigret profile fields, personal-site `mailto:` | Their edge here is stolen-credential corpora. Not implemented by design. |
| Breach records | 40B+ records incl. contents | metadata only: which breach, date, data classes | HIBP/XON. No contents, ever. |
| Infostealer logs | yes | **never** | Hard constraint. |
| Licensed people-search | yes (`people_search`) | not yet — key-gated connector planned | PDL / Whitepages Pro. |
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
