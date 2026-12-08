# AGENTS.md

Single source of agent instructions for EDITH. CLAUDE.md, GEMINI.md and
.github/copilot-instructions.md only point here. Part 1 is what the owner has said;
Part 2 is the code as it is. Open other docs only when the task needs them (see "Other docs").

## Part 1. Owner's requirements

What EDITH is
- EDITH, "Every Digital Identity, Traced Here". A people-finder: "just for finding ppl and there info".
- Private, "just for me for now", locked to the owner. Palantir Gotham-style UI.

Legality
- Not built for legal or evidentiary use. It is a people-finder.

Security ("keep it extremely secure"; top priority)
- Two gates: Cloudflare Access (only the owner's email) and EDITH's own login.
- Nothing exposed inbound: engine binds 127.0.0.1; cloudflared dials out.
- Secrets and the tunnel token never go on GitHub. `.env` stays on the server; auto-update pulls only code.
- Saved-profile data encrypted at rest; profile key in the server's `.env`, also kept off the server.
- Data stays on the owner's server: no third party, no cloud sync.
- Login rate limiting.

Roadmap, as the owner described it
- Like Intelbase (intelbase.is), with better coverage and accuracy.
- Name lookup alongside username, email, phone.
- Optional per-fact yes/no/maybe verification ("you can but dont have to").
- Persistent per-person profiles; confirmed facts carry over to the next lookup.
- Link usernames, emails and IPs many-to-many across a person's identities.
- Confirmed facts act as anchors that surface more.

Process
- The owner sets direction and roadmap, working with a team of people and AI agents.
- Agents work through PRs; CI must be green. The owner merges; agents do not.
- No deploy or DNS changes without the owner's yes.

## Part 2. Code facts

- Engine: Python FastAPI JSON API (`edith/`). Site: static files + one Pages Function on Cloudflare Pages (`web/`).
- Breach lookups return breach names, dates, sizes and exposed data types.
- Photo geolocation: metadata GPS, then GeoCLIP (local), then Claude/Gemini only when their key is set.
- Profiles (`edith/profiles/`): AES-256-GCM under `EDITH_PROFILE_KEY`, HMAC-SHA256 blind indexes; store is off without a key. `api.py` serves `/api/profiles/*` and `/api/cases/{id}/save`; `card.py` resolves the person card. People pages are in `web/public/app.js`.
- Login throttle (`edith/auth.py` `LoginThrottle`): 5 failures in 300 s locks logins until the window passes.
- Settings: all in `.env.example`. The engine won't start without `EDITH_PASSWORD_HASH` and `EDITH_SECRET_KEY`.

Layout
```
edith/web.py         API routes      edith/auth.py     scrypt login, throttle
edith/access.py      Access token    edith/jobs.py     worker threads
edith/db.py          SQLite          edith/correlate.py cross-checks, pivots
edith/modules/       one file per lookup (Module.run -> ModuleResult)
edith/enrich.py      profile fields (pictures, dates, bio, counts) into one shape
edith/avatars.py     fetches profile pictures for the site, public addresses only
edith/profiles/      encrypted store, graph, card, API
edith/geo/           photo metadata, geolocation backends, scoring
web/public/          app.js (whole site), style.css, icons.js, index.html, _headers, _redirects
web/functions/api/   Pages Function: checks Access, forwards /api/*
tests/  web/test/    engine pytest, site node tests
flowsint/            Flowsint (UI + graph) with EDITH's enrichers and locks; see flowsint/UPSTREAM.md
deploy/  compose.yaml  Dockerfile   server setup, auto-update, CI checks
```

Commands
```bash
pip install -e ".[dev]"            # Python 3.10+; extras: .[geoclip] (3.11+, PyTorch), .[heic]
pytest                             # engine tests
cd web && npm test                 # site tests (Node 20+, no deps)
python -m edith hash-password      # value for EDITH_PASSWORD_HASH
python -m edith serve              # engine on 127.0.0.1:8000
node web/dev.mjs                   # site on 127.0.0.1:8787
python -m edith.profiles keygen|check|rotate
```

CI (`.github/workflows`): `tests.yml` runs pytest (3.11, 3.13) and `npm test` (Node 22). `deploy.yml` runs shellcheck, compose config, `deploy/ci/setup_check.py`, and an ARM image build + login smoke test + GeoCLIP check.

Deploy: merging to `main` deploys. Pages builds `web/` (output `public`); the server's `edith-update.timer` runs `deploy/update.sh` every 15 min (fast-forward + rebuild).

New lookup module: subclass `edith.modules.Module` (`name`, `label`, `kinds`), return `ModuleResult` of `Finding`s, add to `all_modules()`. Put names/usernames/emails/phones/links/locations in `Finding.data` under those keys; profile pictures under `avatars`, dated activity under `events` (`[{"date", "what"}]`), plus `bio`, `stats`, `work`; `edith.enrich` turns a site's raw profile fields into these keys. New geo backend: a function in `edith/geo/pipeline.py` `REASONERS` returning `AgentResult`.

## Other docs (open only when needed)

- `docs/HANDOFF.md`: current task board, API contract for profiles, `app.js` conventions. Open when picking up a task or touching the site.
- `README.md`: per-module sources, costs, accuracy, geolocation details. Open when changing a module.
- `docs/DEPLOY.md`: server, tunnel, Access and Pages setup. Open only for deploy work.
