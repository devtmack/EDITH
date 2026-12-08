# EDITH engine

The backend for EDITH: give it a username, an email, a phone number or a name, and it
grows a provenance-tracked graph around that seed until it can describe a person.

This is a rebuild, not a refactor. The design and the reasoning behind it are in
[ARCHITECTURE.md](ARCHITECTURE.md); the short version is that **the engine owns the
evidence and Flowsint renders it**, because Flowsint merges nodes on a mutable display
label, discards relationship properties on read, and has no notion of a human confirming
a fact.

## What works today

- **Identity** — canonical values and deterministic ids per kind, so the same handle
  pasted five ways is one node and `john`/`John` never silently merge.
- **Evidence** — every fact is a claim carrying its source, URL, raw snippet, timestamp
  and an explicit basis (platform-observed / self-published / third-party / inferred).
- **Confidence** — numeric, bounded, explainable. Independence is per source, so one
  profile's three fields are not "three sources"; and the *kind of match* counts (an exact
  email beats a name collision 3×).
- **Expansion** — priority BFS with depth, request, entity and wall-clock budgets, cycle
  detection, and deterministic replay.
- **Human loop** — `yes` makes an entity an anchor that overrides the score gate, `no`
  persists so a re-run cannot resurrect a rejected link, `maybe` halves the weight.
- **Safety** — every outbound request resolves DNS itself, refuses any non-public
  answer, and connects to the pinned IP, so a rebinding name cannot reach metadata or
  the LAN.
- **Sources** — Gravatar, libphonenumber, GitHub (commit-email, profile, exact-name search), PGP keyservers (openpgp/Proton/Ubuntu, each at its own trust tier), GitLab, Hacker
  News, npm, dev.to, Keybase, Docker Hub, crates.io and Bitbucket; Twilio Lookup
  (paid, off without keys) for the current carrier and US caller name. All JSON-API platforms, no scraping; each was
  probed live for a clean exists/doesn't-exist answer before being added. Reddit is wired but **disabled**: it
  returns 403 to every unauthenticated read (verified), and pretending otherwise just
  produces "couldn't check" noise.
- **Concurrency** — the sources that accept one entity run in parallel and are persisted in
  a fixed order, so a username search costs the slowest platform rather than the sum.
- **Registration checks** — with `EDITH_HOLEHE=1` (or `--deep`), an email is checked
  against ~121 sites' own signup flows: the site answering "already registered" is a
  platform-observed, exact claim. Opt-in because every check is an uninvited request and
  sites block: run it from the server, not a residential address you care about.
- **Retries** — transient statuses (429/5xx) retry centrally with backoff and honour
  `Retry-After`, charged against the request budget; a source never has to remember.
- **Suggestions** — a name seed yields plausible handles (`johndoe`, `john.doe`, `jdoe`) and
  an email yields its local part, as *leads* the UI can offer as one-click searches. They
  never become claims.
- **Run history** — `GET /api/runs` lists recent runs with their reports, so a UI can show
  what was done and when.
- **Background runs** — `background: true` returns a `run_id` at once; poll
  `GET /api/runs/{id}`. A restart marks interrupted runs `error` instead of leaving them
  "running" forever.
- **Caching** — source results are cached per (source, kind, value) with a TTL, so a
  re-run does not burn XposedOrNot's 25/hour or GitHub's 10 searches/minute. `fresh: true`
  (or `--fresh`) bypasses it.
- **Merge** — `POST /api/merge` collapses identifiers into one person, as a
  `human_confirmed` link that can be seen and later reversed.
- **Forgetting** — `DELETE /api/entities/{id}` removes a node and every claim touching it,
  in both directions. A people-tool has to be able to forget someone.
- **Profiles** — the graph resolves to a card (name, picture, place, employer, school),
  each field carrying its score and sources, or empty with a reason. Weak links cannot
  pull a stranger's facts in; a human `no` is kept but never used.
- **API** — `POST /api/runs`, `GET /api/graph`, `GET /api/profiles/{id}`,
  `POST /api/claims/{id}/confirm`, `GET /api/entities/{id}`, `GET /api/sources`.

131 tests, no network and no database server required.

## Layout

```
src/edith_engine/
  model/      kinds, entity canonicalisation, claims, confidence
  net.py      SSRF-pinned HTTP client with size caps
  sources/    one file per external source; base.py defines the contract
  store/      SQLite graph (entities, claims, runs, run_steps)
  runner.py   the budgeted BFS
  api.py      HTTP surface for enrichers and the CLI
  seeds.py    "what did the user paste" detection
  cli.py      run one expansion
  serve.py    run the API
tests/
docs/
  CATALOG.md          verified source catalog (cost, limits, precision, legal)
  FLOWSINT-ADAPTER.md the contract for porting EDITH into Flowsint's UI
```

## Running

Quick try: `./scripts/try.sh torvalds` runs one search and prints the card; the first run makes `.venv` and installs the engine.
Any username, email, phone or name works, and extra flags go to `python -m edith_engine.cli` (e.g. `--depth 1`).

This machine's Python 3.12 is a relocated build, so venvs and plain `pytest` do not work.
Use the `.pydeps` pattern:

```bash
export PYTHONHOME="$HOME/.local/opt/python3.12"
export PYTHONPATH="$PWD/src:$PWD/.pydeps"
"$HOME/.local/bin/python3.12" -m pip install --target ./.pydeps -r <(echo -e "pydantic\nhttpx\nphonenumbers\npytest\npytest-asyncio")
"$HOME/.local/bin/python3.12" -m pytest
```

In Docker (the way it runs on the server):

```bash
EDITH_ENGINE_TOKEN=$(openssl rand -hex 32) \
  docker compose -f docker-compose.engine.yml up -d
```

The image installs the package, runs as a non-root user, healthchecks `/healthz`, keeps the
database on a named volume, and **publishes no ports** — the Flowsint API reaches it on a
private compose network as `http://edith-engine:8100`.

Serve the API directly (for the Flowsint enrichers):

```bash
"$HOME/.local/bin/python3.12" -m edith_engine.serve --db data/edith.db --port 8100
curl -s localhost:8100/api/sources | head
```

Run a search:

```bash
export PYTHONHOME="$HOME/.local/opt/python3.12"
export PYTHONPATH="$PWD/src:$PWD/.pydeps"
"$HOME/.local/bin/python3.12" -m edith_engine.cli +16502530000
"$HOME/.local/bin/python3.12" -m edith_engine.cli someone@example.com --depth 2
```

## Adding a source

Subclass `Source`, declare a `SourceMeta` (what it accepts, what it produces, its basis,
cost and rate), implement `run(subject, ctx)`, and emit claims through `ctx`. Do not
score your own output, do not write to the store, and do not decide what to search next —
that is the engine's job. `sources/gravatar.py` is the smallest complete example.

## C1 in code

`src/edith_engine/sources/maigret_scoring.py` implements the Maigret confidence taxonomy from
`docs/research/C1-maigret-confidence.md` as a pure, tested function: a bare 2xx is a 0.20
lead, a shared handle is never an exact match, and a blocked check is never evidence.

## Not done yet

Sources are the work: the username sweep, GitHub email linkage, holehe-style signup
probes, PGP keyservers, breach metadata, and website/JSON-LD mining. Then the HTTP API,
then the Flowsint adapter.

**Not in scope:** photo geolocation and reverse-image search. There is no `image` seed,
no EXIF/GPS reading, no visual-location model and no face matching in this engine — image
tooling is handled separately. Profile-picture URLs remain, because an avatar hash is an
identifier that links accounts.
