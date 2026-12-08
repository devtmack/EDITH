# EDITH

Every Digital Identity, Traced Here. A personal, login-gated OSINT workbench.

Type a username, email, phone number or full name, or upload a photo. EDITH runs every
lookup module that handles it in the background, saves the run as a case, scores each
hit, cross-checks hits between tools and linked cases, and suggests the next
identifiers to pivot on.

## Modules

| Module | Input | Source | Cost |
|---|---|---|---|
| Accounts by username | username | [Maigret](https://github.com/soxoj/maigret) (MIT), top 1,000 of its ~11,000 sites, with each found profile read for details | free |
| Accounts by email | email | [holehe](https://github.com/megadose/holehe) (GPL-3.0), ~120 sites' sign-up forms | free |
| Gravatar profile | email | Gravatar public profile API | free |
| GitHub account by email | email | GitHub public commit and user search: the account with this email verified, names used in commits, commit dates, repos | free (token optional) |
| Duolingo account by email | email | Duolingo's public user API: username, name, picture, sign-up date, country, courses, linked Google/Facebook/phone | free |
| PGP keys and Proton mailbox | email | keys.openpgp.org, Proton's key server, keyserver.ubuntu.com: names and other addresses on the keys, key dates | free |
| Breach names | email | XposedOrNot API (MIT), enriched from HIBP's public breach catalog | free, no key, ~100 a day |
| Breach names, second source | email | Have I Been Pwned API | paid key, off without one |
| Number details | phone | Google libphonenumber (Apache-2.0): country, region, line type, original carrier, time zones, formats | free, offline |
| Live carrier and caller name | phone | Twilio Lookup: current carrier after porting, US caller name | paid, off without credentials |
| GitHub profiles by name | name | GitHub public user search | free (token optional) |
| Search leads | all | exact-match Google, Bing and DuckDuckGo searches (every phone format), likely usernames for a name | free, nothing fetched |
| Photo metadata | photo | EXIF, GPS, XMP (incl. DJI drone), IPTC, read locally | free |
| Photo geolocation | photo | GeoCLIP (local), or Claude / Gemini + OpenStreetMap (Nominatim, Overpass); optional Google Vision, Street View, Mapillary | Free with GeoCLIP installed; Claude or Gemini key for clue reading |

Breach results list the breach name, date, size and the types of data it exposed
(for example passwords, phone numbers, government IDs).

## Profile details

Finding an account is half of it. For every account found, EDITH keeps what the
profile says about the person, in the same shape whatever the site
(`edith/enrich.py`): profile pictures, names, bio, location, employer or school,
follower and post counts, linked accounts and links, and dates (signed up, last
active, profile edited). Maigret reads them from the profile page and, with its
enrich step (`EDITH_MAIGRET_ENRICH`, on by default), from the site's own profile
API where it knows one.

The case page gathers them from the case and its linked cases:

- **Profile pictures.** Every picture found, side by side. The engine fetches each
  one and sends the browser a re-encoded 256 px JPEG, so the browser never contacts
  the site and the site's CSP stays `img-src 'self'`. The fetch only connects to
  public internet addresses (checked on the address actually used, so DNS can't
  point it at the server's own network or the cloud metadata service), reads at
  most 5 MB, and keeps pictures in memory only (`edith/avatars.py`). Pictures are
  shown for you to compare; EDITH does no face matching.
- **Activity timeline.** Every dated event, oldest first: accounts created, last
  seen, profile edits, PGP keys made, commits, breaches. Dates are shown as the
  site gives them (year, month or day). Commit dates come from the author's
  computer and can be anything; a Proton key's date is about when the mailbox
  was made.
- **Phones** found on profiles join names, usernames, emails, locations and links
  in the identity picture, and become pivots.

The email lookups send the address to GitHub, Duolingo, keys.openpgp.org, Proton
and keyserver.ubuntu.com, the same way holehe and XposedOrNot already see it.

## Accuracy

- **Confidence per hit.** Maigret hits are rated by how the site was checked: profile
  page parsed for identity data = high; page-text check = medium; status-code or
  redirect check (prone to soft-404 false positives) = low. holehe and Gravatar hits
  come straight from the site, so they are high. So do Duolingo's answer, a GitHub
  account that commits are linked to (GitHub links a commit only when the account
  has that email verified), and keys on keys.openpgp.org (which shows an address
  only after its owner confirmed it) and Proton. Commits GitHub can't link to an
  account, and GitHub profiles found by its email search that don't show the
  address, are medium; so are keys on keyserver.ubuntu.com, which accepts any key
  with any address. HIBP: verified breach = high,
  unverified = medium, fabricated or spam list = low. XposedOrNot hits are matched to
  HIBP's public catalog by name (then domain) and rated the same way; a breach the
  catalog doesn't list is medium and labelled. When both breach sources list the
  same breach, it is marked confirmed and goes up one level.
- **False-positive filtering.** Maigret's known-broken sites are skipped. Blocked,
  rate-limited and timed-out checks are counted as "couldn't check", never as hits.
- **Email account checks.** EDITH runs holehe's ~120 checks itself: 8 at a time
  (`EDITH_HOLEHE_CONCURRENCY`), with current browser user agents in place of
  holehe's 2015-era ones, and up to 2 slower retry rounds with backoff for
  rate-limited, blocked or timed-out checks. Every failure gets a reason (rate-limited,
  blocked, timed out, network, or site changed), saved in the job's stats. A site
  whose check failed on 3 searches in a row is reported as out of service, not as a
  failure of this search, until it answers again. To see each site's answer from the
  server's own IP: `docker compose exec edith python -m edith email-sites someone@example.com`.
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

## Saved profiles

`edith/profiles/` keeps one profile per person that persists across lookups, so a
later search of the same person reads back what's already known. Open **People** in
the site to see them, mark an item yes / maybe / no with one click, add identifiers,
facts and links by hand, or merge two people. A case page offers "Save findings to a
person", and shows the saved person already holding the search term.

**The card.** Each person is resolved into the five things you want to know, with the
provenance behind every one: name, picture, primary IP, home address and most frequent
address. Anything the sources haven't supplied stays empty and says why; nothing is
invented. The **pin** is the smallest place the evidence defends — an address if one
was given, otherwise city and region ("Richmond, VA"), never a street that wasn't
reported. Values are marked confirmed (you said yes), derived (a source reported it) or
guessed (worked out from a handle). `edith/profiles/card.py` is pure and tested.

- **Identifiers** (username, email, phone, IP, name, platform account like
  `instagram:johndoe123`, profile link) link many-to-many: one profile holds many,
  and one identifier can sit on several profiles until you decide whose it is.
- **Links between identifiers** (this email registered this username, this username
  seen with that one) form a graph around each person.
- **Facts** (location, employer, breach names, notes, and from the accounts found:
  profile pictures, work, bio and dated activity) hang off a profile.
- **Every item keeps its sources** (module, site, URL, case and finding) and a confirm
  state you set: unset (default), yes, no or maybe. A "no" is kept, so the same thing
  found again later doesn't come back as new.
- `ingest_case()` saves a case's results (and its linked cases) into a profile, all
  unset; `profiles_for_case()` finds saved profiles that already hold a case's search term.
- Linking uses identifiers, metadata and your own marks.

**Security.** Everything that says something about a person (labels, notes,
identifier values, facts, sources) is encrypted with AES-256-GCM under
`EDITH_PROFILE_KEY`; lookups use keyed blind indexes (HMAC-SHA256), so the database
file alone shows structure (kinds, confirm states, timestamps, which rows share a
value) but never the values. Each value is bound to its row, the store won't open
with the wrong key, deleted pages are zeroed, and the file is owner-only. The key
lives in `.env`, outside the `data/` folder, so a copied database or backup is
unreadable on its own; it does not protect against someone who controls the running
server. Without a key the store stays off rather than writing anything unencrypted.

```
python -m edith.profiles keygen   # make EDITH_PROFILE_KEY
python -m edith.profiles check    # open the store with the current key
python -m edith.profiles rotate   # re-encrypt under a new key (read from stdin)
```

## Photo geolocation

Upload a photo on the home page (JPEG, PNG, WebP, TIFF; HEIC with `pip install ".[heic]"`).
Two modules run:

1. **Metadata** (always on, nothing leaves the server). GPS from EXIF or XMP, camera
   and serial, capture time and UTC offset (derived from the GPS clock when the
   camera didn't record one), city or country typed into IPTC/XMP, drone altitude and
   heading, signs of editing, and file-name patterns (WhatsApp, Telegram, Pixel...).
2. **Geolocation from the picture.** It mixes backends, picked with
   `EDITH_GEO_BACKEND` (default `auto`):
   - **GeoCLIP** (free, local, MIT licence). On by default once installed with
     `pip install ".[geoclip]"` (Python 3.11+ and PyTorch; it downloads its weights
     from Hugging Face on first use). It matches how the scene looks against a world
     map of geotagged photos. It reads no text, so treat it as region-level: its
     candidates get a 150 km radius and at most 0.5 confidence. With Claude or Gemini
     on, its points are passed to them as a weak hint instead.
   - **Claude agent** (`ANTHROPIC_API_KEY`, paid, used first when set). Claude looks
     at the photo, zooms into parts of it at full resolution, reads signs, language,
     road markings, plate style, architecture, vegetation and shadows, then checks its
     guesses with OpenStreetMap searches (place names, street names, Overpass feature
     queries) and sun-angle maths. With `GOOGLE_MAPS_API_KEY` or `MAPILLARY_TOKEN` it
     can pull street-level images to compare.
   - **Gemini** (`GEMINI_API_KEY`, free tier available, used when Claude is off). One
     look at the photo with no tools; it returns candidates and the names it read
     (shops, streets, stations), and EDITH searches OSM for those names around the
     candidates. Only those searches count as checks. **Privacy:** Google's pricing
     page lists free-tier content as "used to improve our products" (checked Dec 4,
     2026), so photos sent on a free key may be kept by Google. Use a paid key, or
     leave it off, for anything sensitive. The case page warns when Gemini was used.

   Each candidate shows its reasoning, evidence, map links and which searches backed
   it. A new backend is a function in `edith/geo/pipeline.py`'s `REASONERS` that
   returns an `AgentResult`.

If the file already has GPS, the visual models are skipped (set
`EDITH_GEO_ALWAYS_AGENT=true` to have them check the picture against the GPS).
There is also a command line: `python -m edith.geo photo.jpg [--metadata-only]`.

**Confidence is capped by what was checked, not by what the model says.** A
candidate no map search landed near is capped at 0.55, one independent source at
0.80, two or more at 0.95. GPS in the file counts as 0.90 (0.70 if the file was
edited). Street-level imagery only counts when the agent called it a strong match.

**Prompt injection.** Text in the photo, metadata and every tool result are treated
as evidence, not instructions. If the photo seems to address an AI, the agent flags
it and the case page shows a warning.

**What leaves the server.** Metadata reading: nothing. GeoCLIP: the photo stays
here; only its guessed coordinates go to Nominatim to put a place name on them. Claude: the photo, its
metadata and your note go to Anthropic. Gemini: the same go to Google, plus the names
it read go to OSM. Both send place names and coordinates to the
OpenStreetMap servers (or your own instances via `EDITH_NOMINATIM_URL` /
`EDITH_OVERPASS_URL`). Google Vision: the photo goes to Google, and web detection
is a reverse image search. Street View and Mapillary: coordinates only.

**Cost.** Claude Opus 5.5 is $4 per million input tokens and $20 per million output
tokens, cache reads $0.20 (Anthropic's model docs, checked Dec 4, 2026). A run sends
the photo and every step's history again, mostly from cache; the case page shows the
tokens each run used. Google Vision and Street View are billed by Google per request;
see their pricing pages before turning them on. Gemini has a free tier with daily
limits shown in Google AI Studio (gemini-3.8-flash is free there as of Dec 4, 2026).
Mapillary, OSM and GeoCLIP are free.

**Accuracy, honestly.** Measured so far without an API key, so not the full agent:
- Metadata: GPS read correctly on 42 of 42 sample photos from the
  metadata-extractor test set (compared against that library's own output).
- Pixels only, no tools: Claude read 35 of those photos with GPS stripped and
  guessed. Within 1 km: 8/35 (23%), 25 km: 16/35 (46%), 200 km: 23/35 (66%),
  750 km: 31/35 (89%), 2500 km: 33/35 (94%); median error 97 km. 11 of the 12
  guesses it rated 0.5 or higher were within 25 km. Most exact hits were famous
  landmarks, so this set flatters it. In one miss it read a street sign correctly
  but guessed the wrong city, which is the case the OSM search tools are for.
- GeoCLIP and Gemini have not been run here either (no PyTorch, no Gemini key);
  both are tested with stand-ins.
- The full agent with OSM tools has only been tested with a scripted stand-in for
  Claude. Run `python -m edith.geo.eval manifest.csv --strip-gps --yes` on your own
  photos with known locations once GeoCLIP is installed or a key is set, to get a real number.

## Run it locally

Python 3.10 or newer.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
python -m edith hash-password          # paste the output into EDITH_PASSWORD_HASH
python -c "import secrets; print(secrets.token_urlsafe(48))"   # paste into EDITH_SECRET_KEY
python -m edith serve                  # the engine, on 127.0.0.1:8000
node web/dev.mjs                       # the site, on http://127.0.0.1:8787 (Node 20+)
```

Run the tests with `pytest`, and the site's with `cd web && npm test`.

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

## Deploying

EDITH is split in two. The website (`web/`) is a Cloudflare Pages site at
osint.mackdesk.com. The engine (`edith/`), a JSON API that runs the lookups and keeps the
cases, runs in Docker on a server behind a Cloudflare Tunnel (no open ports). Cloudflare
Access guards both, and EDITH's own login sits behind that. The server can pull `main`
from GitHub every 15 minutes and rebuild, so merging a PR deploys it.
Step by step, including Oracle's signup choices and its idle-server rule:
[docs/DEPLOY.md](docs/DEPLOY.md).

The same setup runs anywhere with Docker: `docker compose up -d` with a `.env` next to
`compose.yaml`. Lookups go out from the server's IP, so some sites may rate-limit a
datacenter address; `EDITH_PROXY` can route them elsewhere.

## Adding a module

Subclass `edith.modules.Module`, set `name`, `label` and `kinds` (the input types it
accepts), return a `ModuleResult` of `Finding`s from `run`, and add it to
`all_modules()`. Set `wants_kind = True` if one module handles several input kinds.
Put names, usernames, emails, links and locations in a finding's
`data` under those keys and cross-checking picks them up. Photo modules take the
`image` kind, whose query is the upload's SHA-256.

## Layout

```
edith/
  web.py         engine JSON API: login, search, cases
  access.py      checks the Cloudflare Access token on every engine request
  jobs.py        background worker threads
  db.py          SQLite: cases, jobs, findings
  correlate.py   cross-checking, identity picture, pivots
  modules/       one file per lookup
  geo/           photo metadata, geolocation agent, OSM and Google clients, scoring
web/
  public/        the website (Cloudflare Pages): app.js, icons.js, style.css, _headers
  functions/     Pages Function that checks Access and passes /api/* to the engine
  dev.mjs        local site server for development
deploy/          server setup, auto-update, CI checks
docs/DEPLOY.md   how to put it on a server
tests/
```
