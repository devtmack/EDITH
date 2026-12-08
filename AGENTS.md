# AGENTS.md

Instructions for any AI agent working in this repository (Claude Code, Codex, Cursor,
GitHub Copilot, Gemini and others). This file is the single source of truth. Other agent
files in the repo (CLAUDE.md, GEMINI.md, .github/copilot-instructions.md,
.cursor/rules/agents.mdc) only point here.

Part 1 is what the owner has said. Part 2 describes the code as it is.

## Part 1. The owner's requirements

### What EDITH is

- Name: EDITH, "Every Digital Identity, Traced Here".
- Purpose, in the owner's words: "just for finding ppl and there info". A people-finder.
- Private: "just for me for now". Locked to the owner.
- UI style: Palantir Gotham look.

### Legality

- EDITH is not built for legal or evidentiary use. It is a people-finder.
- The owner has a long-term interest in law-enforcement and national-security use.

### Security

- Owner's requirement: "keep it extremely secure". Security is top priority.
- Two gates in front of EDITH: Cloudflare Access (only the owner's email is allowed)
  and EDITH's own login.
- The server exposes nothing inbound. The engine binds to 127.0.0.1; cloudflared dials
  out to Cloudflare.
- Secrets and the tunnel token never go on GitHub. `.env` stays on the server; the
  auto-update pulls only code.
- Saved-profile data is encrypted at rest. The profile key lives in the server's `.env`
  and is also kept off the server.
- Data stays on the owner's server: no third party, no cloud sync.
- Login rate limiting.

### Roadmap, as the owner described it

- Like Intelbase (intelbase.is), with better coverage and accuracy.
- Name lookup alongside username, email and phone.
- Per-fact yes/no/maybe verification. Optional: "you can but dont have to".
- Persistent per-person profiles, so confirmed facts carry over to the next lookup of
  that person.
- Linking usernames to emails and IPs, many-to-many, across a person's identities.
- Confirmed facts act as anchors that surface more.

### How work is done

- The owner sets EDITH's direction and roadmap, working with a team of people and AI
  agents.
- Agents work through pull requests. CI must be green.
- The owner merges. Agents do not merge.
- No deploy or DNS changes without the owner's yes.

## Part 2. The code as it is

### What it does

A login-gated OSINT workbench. Input a username, email, phone number or full name, or
upload a photo. Every module that handles that input runs in the background; the run is
saved as a case; hits are scored, cross-checked between tools and linked cases, and
identifiers to pivot on are suggested. README.md has the full module table.

- Breach lookups return breach names, dates, sizes and the types of data exposed. They
  do not fetch, store or show leaked contents (no passwords, hashes, cookies or
  stealer-log contents).
- Photo geolocation: GPS from metadata first, then GeoCLIP (local), then Claude or
  Gemini only when their API key is set.
- Saved profiles (`edith/profiles/`): one profile per person across lookups;
  identifiers link many-to-many; each item keeps its sources and a confirm state
  (unset, yes, no, maybe). Values are encrypted with AES-256-GCM under
  `EDITH_PROFILE_KEY`; lookups use HMAC-SHA256 blind indexes. Without a key the store
  stays off. Linking uses identifiers, metadata and the owner's marks.
  `api.py` serves `/api/profiles/*` and `/api/cases/{id}/save`; `card.py` resolves a
  person into name, picture, primary IP, home address, most frequent address and a
  place pin, each with provenance. The site's People pages are in `web/public/app.js`.
- Login throttle (`edith/auth.py`, `LoginThrottle`): after 5 failed logins within
  300 seconds, logins are refused until the window passes.

### Layout

```
edith/              engine (Python, FastAPI JSON API)
  __main__.py       CLI: `serve`, `hash-password`
  web.py            API: login, search, cases
  access.py         checks the Cloudflare Access token on every engine request
  auth.py           password hashing (scrypt) and login throttle
  config.py         settings from environment variables
  jobs.py           background worker threads
  db.py             SQLite: cases, jobs, findings
  correlate.py      cross-checking, identity picture, pivots
  graph.py, inputs.py
  enrich.py         profile fields (pictures, dates, bio, counts) into one shape
  avatars.py        fetches profile pictures for the site, public addresses only
  modules/          one file per lookup module
  profiles/         encrypted per-person profile store, identifier graph, card, API
  geo/              photo metadata, geolocation backends, OSM and Google clients, scoring
web/                website (Cloudflare Pages)
  public/           static site: index.html, app.js, icons.js, style.css, _headers
  functions/api/    Pages Function: checks Access, forwards /api/* to the engine
  dev.mjs           local dev server
  test/             Node tests
tests/              pytest tests for the engine
deploy/             setup.sh, update.sh, systemd timer, CI check scripts
docs/DEPLOY.md      server, Cloudflare Tunnel, Access and Pages setup
compose.yaml        engine + cloudflared containers (host networking)
Dockerfile          engine image
.env.example        every setting, with comments
```

### Run locally

Python 3.10 or newer; Node 20 or newer for the site.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
python -m edith hash-password      # value for EDITH_PASSWORD_HASH
python -c "import secrets; print(secrets.token_urlsafe(48))"   # value for EDITH_SECRET_KEY
python -m edith serve              # engine on 127.0.0.1:8000
node web/dev.mjs                   # site on http://127.0.0.1:8787
```

The engine refuses to start without a password hash and a secret key. Optional extras:
`.[geoclip]` (Python 3.11+, PyTorch), `.[heic]`.

Profile store commands:

```bash
python -m edith.profiles keygen    # make EDITH_PROFILE_KEY
python -m edith.profiles check     # open the store with the current key
python -m edith.profiles rotate    # re-encrypt under a new key (read from stdin)
```

### Test

```bash
pytest                    # engine
cd web && npm test        # site and Pages Function (node --test, no dependencies)
```

### CI (.github/workflows)

- `tests.yml`: pytest on Python 3.11 and 3.13; `npm test` in `web/` on Node 22.
- `deploy.yml`: shellcheck on `deploy/*.sh`; `docker compose config` without a tunnel
  token; `deploy/ci/setup_check.py`; on an ARM runner, builds the image, starts the
  engine, logs in (`deploy/ci/smoke.py`), runs GeoCLIP once, checks restart.

### Build and deploy

- Website: Cloudflare Pages project, root directory `web`, output `public`, production
  branch `main`.
- Engine: Docker on the owner's server via `compose.yaml`, behind a Cloudflare Tunnel
  and Cloudflare Access. `deploy/update.sh` (run by `edith-update.timer` every 15
  minutes) fast-forwards to `origin/main` and rebuilds when there are new commits.
  Merging to `main` deploys.
- Settings and secrets: `.env` next to `compose.yaml` on the server, not in git.
- Full steps: docs/DEPLOY.md.

### Adding a lookup module

Subclass `edith.modules.Module`, set `name`, `label` and `kinds`, return a
`ModuleResult` of `Finding`s from `run`, and add it to `all_modules()`. Names,
usernames, emails, phones, links and locations go in a finding's `data` under those
keys for cross-checking. Profile pictures go under `avatars`, dated activity under
`events` (`[{"date", "what"}]`), plus `bio`, `stats` and `work`; `edith.enrich`
turns a site's raw profile fields into these keys. Photo modules take the `image` kind. A new geolocation backend is a
function in `edith/geo/pipeline.py`'s `REASONERS` returning an `AgentResult`.
