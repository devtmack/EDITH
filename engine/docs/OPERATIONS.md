# Operations

Running the engine and Flowsint on one server. Every command here is based on files in
this repo; where the repo has no file or setting for a step, this doc says so. Values in
`<angle brackets>` are placeholders. Commands assume the repo is checked out on the server
and you are in its root.

## Gaps in the repo today

Read these first. Each one stops the two stacks working together as shipped.

1. **No file joins the two stacks.** `engine/docker-compose.engine.yml` puts the engine on
   its own `edith` network; `flowsint/docker-compose.prod.yml` uses `flowsint_network`, and
   its `api` and `celery` services have no `EDITH_ENGINE_URL`. Unset, that defaults to
   `http://127.0.0.1:8100`, which inside a container is the container itself, so every
   EDITH enricher fails. See "Joining the stacks" below.
2. **Prod Flowsint runs upstream images.** `docker-compose.prod.yml` pulls
   `ghcr.io/flowsint/flowsint-api` and `flowsint-app`. Those are upstream builds, so they
   do not contain EDITH's enrichers, `edith_guard` or the `nodeKey` patch
   (`flowsint/UPSTREAM.md`). Running EDITH's Flowsint needs images built from `flowsint/`;
   no compose file here does that for prod.
3. **Flowsint does not send the engine token.** The engine checks
   `Authorization: Bearer <EDITH_ENGINE_TOKEN>` on everything but `/healthz`
   (`src/edith_engine/api.py`). The Flowsint client
   (`flowsint-enrichers/.../person_osint/_client.py`) sends no header, so with the token
   set every run is refused with 401.
4. **`EDITH_MAIGRET` is not passed into the engine container.** The compose file does not
   list it, so the Maigret sweep is off in Docker until you add it under `environment:`.
5. **`EDITH_CONTACT` is passed but unused.** Nothing in `engine/src` reads it.
6. **The Flowsint UI port is on all interfaces.** `app` publishes `5173:8080`, not
   `127.0.0.1:5173:8080`. The other Flowsint ports are loopback only. Make sure nothing
   outside the server can reach 5173.
7. **The engine database is not encrypted.** `/data/edith.db` is plain SQLite (WAL). The
   volume and every backup of it hold the people data in the clear.

## Running

Engine. Secrets go in `engine/.env` on the server (git-ignored); Compose reads it because
it sits next to the compose file.

```bash
cd engine
cat > .env <<'EOF'
EDITH_ENGINE_TOKEN=<openssl rand -hex 32>
GITHUB_TOKEN=<optional>
EOF
chmod 600 .env
docker compose -f docker-compose.engine.yml up -d --build
docker compose -f docker-compose.engine.yml ps        # STATUS should say (healthy)
```

The engine publishes no ports. It listens on 8100 inside its container only.

Flowsint:

```bash
cd flowsint
make prod     # makes .env with AUTH_SECRET and MASTER_VAULT_KEY_V1 if missing, pulls, starts
docker exec flowsint-api-prod python -m app.edith_owner <owner email>   # the one login; needs EDITH's API image (gap 2)
```

Set `NEO4J_PASSWORD` in `flowsint/.env` before the first start; `.env.example` ships
`password`.

### Joining the stacks

Not in the repo. The smallest change is an override file for the Flowsint stack that puts
`api` and `celery` on the engine's network and points them at it. Untested sketch:

```yaml
# flowsint/docker-compose.edith.yml (does not exist yet)
services:
  api:
    environment: [EDITH_ENGINE_URL=http://edith-engine:8100]
    networks: [flowsint_network, edith]
  celery:
    environment: [EDITH_ENGINE_URL=http://edith-engine:8100]
    networks: [flowsint_network, edith]
networks:
  edith:
    external: true
    name: <engine network, from `docker network ls`, e.g. engine_edith>
```

The engine network's real name has the Compose project name in front; check it with
`docker network ls` after the engine is up.

## Settings that matter

| Variable | Where | Effect |
|---|---|---|
| `EDITH_ENGINE_TOKEN` | engine | Shared secret for every route but `/healthz`. Empty means no check. See gap 3. |
| `EDITH_DB_PATH` | engine | Database file. The image and compose set `/data/edith.db`; `serve` takes `--db` and the Dockerfile passes `/data/edith.db`. Leave it. |
| `GITHUB_TOKEN` | engine | Optional. Raises GitHub's rate limits for the GitHub sources. |
| `EDITH_MAIGRET` | engine | `1`/`true`/`yes`/`on` turns on the slow Maigret username sweep. Off by default; see gap 4. |
| `EDITH_ENGINE_URL` | Flowsint `api`, `celery` | Where Flowsint calls the engine. `http://edith-engine:8100` on a shared network. |

Flowsint's own EDITH settings (`EDITH_ACCESS_*`, `EDITH_ALLOW_REGISTER`,
`EDITH_ALLOW_CHAT`) are in `flowsint/UPSTREAM.md`.

## Backup

The engine's data is one SQLite file in the `engine-data` volume, mounted at `/data`. It
runs in WAL mode, so copy it with SQLite's backup API, not `cp`. This works while the
engine runs:

```bash
cd engine
C="docker compose -f docker-compose.engine.yml"
$C exec edith-engine python -c "import sqlite3; sqlite3.connect('/data/edith.db').backup(sqlite3.connect('/data/backup.db'))"
$C cp edith-engine:/data/backup.db ./edith-$(date +%F).db
$C exec edith-engine rm /data/backup.db
chmod 600 edith-*.db
```

The backup holds the people data unencrypted (gap 7). Keep it on the server or on a drive
you own; it does not go to a cloud service. This covers the engine only. Flowsint's
Postgres and Neo4j volumes are separate and the repo has no backup step for them.

## Restore

```bash
cd engine
C="docker compose -f docker-compose.engine.yml"
$C stop edith-engine
docker run --rm -v <engine volume, e.g. engine_engine-data>:/data -v "$PWD":/backup \
  python:3.12-slim sh -c 'rm -f /data/edith.db-wal /data/edith.db-shm \
  && cp /backup/<edith-YYYY-MM-DD.db> /data/edith.db && chown 10001:10001 /data/edith.db'
$C start edith-engine
```

Removing the `-wal` and `-shm` files stops SQLite replaying the old database's log onto
the restored one. UID 10001 is the `edith` user from `engine/Dockerfile`. Find the volume's
real name with `docker volume ls`.

## Rotating the engine token

```bash
cd engine
sed -i "s/^EDITH_ENGINE_TOKEN=.*/EDITH_ENGINE_TOKEN=$(openssl rand -hex 32)/" .env
docker compose -f docker-compose.engine.yml up -d    # recreates the container with the new value
```

Anything that calls the engine needs the new value. Today nothing on the Flowsint side
sends it (gap 3), so there is nothing else to update yet.

## Upgrading

Back up first. Then:

```bash
git pull --ff-only
cd engine && docker compose -f docker-compose.engine.yml up -d --build
cd ../flowsint && make prod    # pulls FLOWSINT_VERSION (default latest) and restarts
```

Set `FLOWSINT_VERSION` in `flowsint/.env` to pin a release instead of `latest`. The
Flowsint `api` container runs database migrations on start; `celery` skips them. To take a
new upstream Flowsint tree into `flowsint/`, follow "Updating from upstream" in
`flowsint/UPSTREAM.md`.

`deploy/update.sh` and its timer update the old `edith/` stack in the root `compose.yaml`.
They do not touch the engine or Flowsint.

## When the UI says the engine is unreachable

The sketch log shows `EDITH engine couldn't run <kind> <value>: <error>`. Check in this
order:

1. **Is the engine up?** `docker compose -f engine/docker-compose.engine.yml ps` should
   show it `(healthy)`. If not, read `docker compose -f engine/docker-compose.engine.yml
   logs --tail 50 edith-engine`.
2. **Can Flowsint reach it?** Enrichers run in the Celery worker, so test from there:

   ```bash
   docker exec flowsint-celery-prod python -c "import os,urllib.request; u=os.getenv('EDITH_ENGINE_URL','http://127.0.0.1:8100'); print(u, urllib.request.urlopen(u+'/healthz', timeout=4).read())"
   ```

   A connection error (`ConnectError` in the sketch log) means `EDITH_ENGINE_URL` is unset
   or wrong, or the worker is not on the engine's network (gap 1).
3. **Is the token refused?** If `/healthz` works but the sketch log shows
   `HTTPStatusError` with 401, the engine has `EDITH_ENGINE_TOKEN` set and Flowsint is not
   sending it (gap 3).


## Build constraints (verified 2026-12-08)

**Do not `pip install` the Flowsint workspace.** `flowsint-enrichers` depends on
`reconcrawl`, `recontrack` and `maigret`, which are declared only as `[tool.uv.sources]` git
references — they are not on PyPI, and `pip` does not read that table. A plain
`pip install ./flowsint/flowsint-enrichers` fails with `No matching distribution found for
reconcrawl`, and `flowsint-core` depends on `flowsint-enrichers`, so installing core fails too.

The images are correct because they build with `uv sync --frozen` (`flowsint-api/Dockerfile`),
which does honour the git sources. Two consequences for deployment:

- The first build needs **network access to GitHub** for those three git dependencies; the
  server must be able to reach them, and a failed fetch looks like a generic build error.
- Local verification of the Flowsint packages outside Docker requires `uv`, not pip.

The engine itself has no such constraint: `pip install "./engine[dev]"` is enough.


## Bringing the UI up (engine + Flowsint together)

`flowsint/docker-compose.edith.yml` is an overlay on Flowsint's production compose. It
exists because the prod file pulls prebuilt `ghcr.io/flowsint` images, which do **not**
contain EDITH's enrichers or the `nodeKey` patch; the overlay builds them from the vendored
source and adds the engine to `flowsint_network`.

```bash
cd flowsint
cp ../.env.example .env            # then fill AUTH_SECRET, MASTER_VAULT_KEY_V1, NEO4J_PASSWORD
docker compose -f docker-compose.prod.yml -f docker-compose.edith.yml up -d --build
docker compose exec api python -m app.edith_owner you@example.com   # the single login
```

Then open `http://<server-ip>:5173`, sign in, and launch `edith_username` on a node.

What to expect:

- **First build is slow and needs GitHub.** The API image runs `uv sync --frozen`, which
  fetches `reconcrawl`, `recontrack` and `maigret` from git. Offline, the build fails with
  a message that looks unrelated (see the constraints section above).
- **The engine is not published to the host.** Nothing on the LAN can reach it; only the
  compose network can. That is deliberate.
- **`EDITH_ENGINE_TOKEN` stays empty by default.** The enricher client does not yet send a
  bearer header, so setting the token without changing the client turns every run into a
  401. Set it only together with that change.
- **Runs are slow by design.** The engine's defaults here are the full 1,000-site sweep and
  the 121 registration checks. Use depth 1 from the UI and expect a minute; results are
  cached per source for an hour.


## Egress, and why it decides email-check coverage

Measured: of 121 registration checks, **57 were refused by the site** from a home IP. A
datacenter IP (the server) will be worse, and a refused check is indistinguishable from
"not registered" unless it is counted as `unknown`.

`EDITH_PROXY` now routes every outbound request through a proxy:

```bash
EDITH_PROXY=socks5://user:pass@host:1080   # needs httpx[socks]
```

Two things to know before using it:

- **It disables the SSRF address pinning.** A proxy resolves and connects on our behalf, so
  the check-at-connect guarantee no longer applies; the proxy's egress policy is what you
  get. The engine logs a warning at startup saying exactly that.
- Coverage, not correctness, is what it buys. Use a proxy whose egress you control and
  whose provider permits this kind of traffic.
