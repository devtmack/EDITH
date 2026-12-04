# EDITH

Every Digital Identity, Traced Here. A personal, login-gated OSINT workbench.

Type a username, email, phone number or full name. EDITH runs every lookup module that handles it in the
background, saves the run as a case, scores each hit, cross-checks hits between tools
and linked cases, and suggests the next identifiers to pivot on.

## Modules

| Module | Input | Source | Cost |
|---|---|---|---|
| Accounts by username | username | [Maigret](https://github.com/soxoj/maigret) (MIT), top N of ~3,000 sites | free |
| Accounts by email | email | [holehe](https://github.com/megadose/holehe) (GPL-3.0), ~120 sites' sign-up forms | free |
| Gravatar profile | email | Gravatar public profile API | free |
| Breach names | email | XposedOrNot API (MIT), enriched from HIBP's public breach catalog | free, no key, ~100 a day |
| Breach names, second source | email | Have I Been Pwned API | paid key, off without one |
| Number details | phone | Google libphonenumber (Apache-2.0): country, region, line type, original carrier, time zones, formats | free, offline |
| Live carrier and caller name | phone | Twilio Lookup: current carrier after porting, US caller name | paid, off without credentials |
| GitHub profiles by name | name | GitHub public user search | free (token optional) |
| Search leads | all | exact-match Google, Bing and DuckDuckGo searches (every phone format), likely usernames for a name | free, nothing fetched |

Breach results list the breach name, date, size and the types of data it exposed
(for example passwords, phone numbers, government IDs). EDITH never fetches, stores
or shows the leaked data itself: no passwords, hashes, cookies or stealer-log contents.

## Accuracy

- **Confidence per hit.** Maigret hits are rated by how the site was checked: profile
  page parsed for identity data = high; page-text check = medium; status-code or
  redirect check (prone to soft-404 false positives) = low. holehe and Gravatar hits
  come straight from the site, so they are high. HIBP: verified breach = high,
  unverified = medium, fabricated or spam list = low. XposedOrNot hits are matched to
  HIBP's public catalog by name (then domain) and rated the same way; a breach the
  catalog doesn't list is medium and labelled. When both breach sources list the
  same breach, it is marked confirmed and goes up one level.
- **False-positive filtering.** Maigret's known-broken sites are skipped. Blocked,
  rate-limited and timed-out checks are counted as "couldn't check", never as hits.
- **Cross-checking.** When two different tools find an account on the same site
  (say Maigret on a username and holehe on a linked email), the hit is marked
  confirmed and its confidence goes up one level.
- **Identity picture.** Names, usernames, locations and linked pages found anywhere
  in a case and its linked cases are merged, with a count of how many sources
  reported each.
- **Pivots.** Identifiers found but not yet searched (linked usernames, names on
  profiles, an email's local part, likely usernames for a full name) become one-click
  searches that open a linked case.
- **Leads are not evidence.** Search links and username guesses are shown apart and
  never count toward confidence or cross-checking.

No data brokers or people-search sites are used.

## Run it locally

Python 3.10 or newer.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
python -m edith hash-password          # paste the output into EDITH_PASSWORD_HASH
python -c "import secrets; print(secrets.token_urlsafe(48))"   # paste into EDITH_SECRET_KEY
python -m edith serve                  # http://127.0.0.1:8000
```

Run the tests with `pytest`.

All settings are in `.env.example`. The app refuses to start without a password hash
and a secret key.

## Breach lookups

Breach names work free out of the box through XposedOrNot (no key, personal and
low-volume use, about 100 lookups a day per IP; results are cached for a day).
EDITH pulls each breach's date, size and exposed data types from HIBP's free public
breach catalog, refreshed daily.

A paid HIBP key is optional and adds a second source to cross-check against. The cheapest plan with email search via
the API is Core 1: $4.39 a month, billed $52.68 a year, 10 requests a minute
(haveibeenpwned.com/subscription, checked Dec 4, 2026). Buy it there, then set
`HIBP_API_KEY` in `.env`. Without a key the module shows as off and everything else works.

## Twilio Lookup (optional)

Twilio's offline-free basics are already covered by libphonenumber. Twilio adds the
current carrier after a number is ported ($0.008 per lookup) and, for US numbers, the
registered caller name (another $0.01 per lookup), per twilio.com/en-us/lookup/pricing
as of Dec 4, 2026. Set `TWILIO_ACCOUNT_SID` and `TWILIO_AUTH_TOKEN`, and
`TWILIO_CALLER_NAME=true` for caller name. Without them the module is off.

## Deploying (not done yet)

Planned address: osint.mackdesk.com. Options, cheapest first:

1. **Small VPS** (Hetzner, DigitalOcean, Lightsail, about $4 to $6 a month): run
   `python -m edith serve` under systemd behind Caddy, which gets HTTPS certificates
   automatically. Point an A record for `osint` at the server.
2. **Fly.io or Railway**: container with a mounted volume for `data/`.
3. **Home machine + Cloudflare Tunnel**: no open ports; Cloudflare Access can add a
   second login in front.

Whichever you pick: set `EDITH_COOKIE_SECURE=true`, keep `serve` bound to 127.0.0.1
behind the proxy, and back up `data/edith.db`. Lookups go out from the server's IP,
so some sites may rate-limit a datacenter address; `EDITH_PROXY` can route them elsewhere.

## Adding a module

Subclass `edith.modules.Module`, set `name`, `label` and `kinds` (the input types it
accepts), return a `ModuleResult` of `Finding`s from `run`, and add it to
`all_modules()`. Set `wants_kind = True` if one module handles several input kinds.
Put names, usernames, emails, links and locations in a finding's
`data` under those keys and cross-checking picks them up. Photo metadata and image
geolocation are next and will add an `image` input kind.

## Layout

```
edith/
  web.py         FastAPI app: login, search, cases
  jobs.py        background worker threads
  db.py          SQLite: cases, jobs, findings
  correlate.py   cross-checking, identity picture, pivots
  modules/       one file per lookup
  templates/     pages
tests/
```
