# Deploying EDITH

The engine runs in Docker on the owner's Linux server, reachable only through a
Cloudflare Tunnel with Cloudflare Access in front. The website is a Cloudflare Pages
site at https://osint.mackdesk.com. The server has no open web ports: cloudflared dials
out to Cloudflare.

## How the pieces fit

- **Website** (`web/`): static pages plus one Pages Function, on Cloudflare Pages.
- **Engine** (`edith/`): JSON API that runs lookups, GeoCLIP and the case database. Runs
  in Docker on the server and serves no pages.

The browser only talks to osint.mackdesk.com. `/api/...` calls go to the Pages Function
(`web/functions/api/[[path]].js`), which checks the owner's Access login, then forwards
to the engine at https://edith-api.mackdesk.com through the tunnel with an Access
service token. Three locks in front of the engine:

1. Cloudflare Access on osint.mackdesk.com (only the owner's email). The Function also
   checks this token, so the `*.pages.dev` address can't get around it.
2. Cloudflare Access on edith-api.mackdesk.com (only the service token). The engine
   checks it too (`EDITH_ACCESS_TEAM_DOMAIN`, `EDITH_ACCESS_AUD`).
3. EDITH's own login, with a CSRF token on every change.

On the server: two containers (EDITH, cloudflared) that restart after a crash or
reboot; a 15-minute timer that pulls new commits on `main` and rebuilds; settings and
secrets only in `/opt/edith/.env`.

`<team>` below is the Zero Trust team name (`<team>.cloudflareaccess.com`).

## 1. Server

Any Linux server with Docker, Docker Compose, git and python3. EDITH runs on x86_64
and ARM. No inbound ports are needed besides SSH.

## 2. Run setup.sh

```bash
curl -fsSL https://raw.githubusercontent.com/devtmack/EDITH/main/deploy/setup.sh -o setup.sh
less setup.sh          # read it first
bash setup.sh          # as a normal user with sudo, not root
```

The script installs Docker, Compose and git with apt-get (it is written for Ubuntu;
that step fails on other distributions), clones EDITH into `/opt/edith`, creates
`/opt/edith/.env` (mode 600) with a random secret key and `EDITH_COOKIE_SECURE=true`,
asks for the EDITH password (12+ characters) and stores only its hash, asks for the
tunnel token (Enter skips; add `TUNNEL_TOKEN='...'` to `.env` later), builds the image,
installs the 15-minute update timer, and starts EDITH (and the tunnel if it has a
token). Running it again skips what is done. Log out and back in once so `docker`
works without `sudo`.

Optional keys (Gemini, Anthropic, HIBP and so on) go in `/opt/edith/.env` in single
quotes, then `docker compose up -d` (or `docker compose up -d edith` until the tunnel
token is set).

## 3. Cloudflare Access on the site

Zero Trust, Access, Applications, Add, Self-hosted: domain `osint.mackdesk.com`; policy
Allow, include "Emails" with only the owner's email; login by one-time PIN or Google.

## 4. Engine behind Access

1. **Service token.** Zero Trust, Access, Service Auth, Create service token, name
   `edith-pages`. Copy the Client ID and Client Secret (the secret is shown once).
2. **Access app for the engine.** Applications, Add, Self-hosted, domain
   `edith-api.mackdesk.com`. One policy: action Service Auth, include Service Token
   `edith-pages`. Copy its Application Audience (AUD) tag.
3. **Engine settings.** In `/opt/edith/.env`:
   ```
   EDITH_ACCESS_TEAM_DOMAIN='<team>.cloudflareaccess.com'
   EDITH_ACCESS_AUD='<AUD tag from step 2>'
   ```
   then `cd /opt/edith && docker compose up -d`.

## 5. Pages project

Workers & Pages, Create, Pages, Connect to Git, `devtmack/EDITH`, production branch
`main`. Framework None, build command empty, root directory `web`, output `public`.
Production variables:

- `EDITH_API_ORIGIN` = `https://edith-api.mackdesk.com`
- `ACCESS_TEAM_DOMAIN` = `<team>.cloudflareaccess.com`
- `ACCESS_AUD` = the AUD tag of the osint.mackdesk.com Access app
- `CF_ACCESS_CLIENT_ID`, `CF_ACCESS_CLIENT_SECRET` from step 4, as Secret type

Custom domains: add `osint.mackdesk.com`. Optional: Settings, General, Access for
preview deployments.

## 6. Cloudflare Tunnel

Zero Trust, Networks, Tunnels, Create a tunnel (Cloudflared), name `edith`. Copy only
the token after `--token`; anyone with it can run the tunnel. Public hostname:
subdomain `edith-api`, domain `mackdesk.com`, service `HTTP`, URL `127.0.0.1:8000`.

```bash
cd /opt/edith
nano .env                                # TUNNEL_TOKEN='paste-token-here'
docker compose up -d
docker compose logs cloudflared | tail   # "Registered tunnel connection"
```

Check: `curl -s https://edith-api.mackdesk.com/api/session` should be stopped by
Access, not answered by EDITH. Opening https://osint.mackdesk.com shows Cloudflare's
login, then EDITH's. If the page loads but searches fail, the Function's error message
names the missing setting.

## Running locally

`python -m edith serve` (engine, 127.0.0.1:8000); `node web/dev.mjs` (site,
http://127.0.0.1:8787, forwards `/api/...` to the engine; Node 20+).

## Everyday commands

From `/opt/edith` on the server.

| What | Command |
|---|---|
| Status | `docker compose ps` |
| Logs | `docker compose logs -f edith` (or `cloudflared`) |
| Update now | `deploy/update.sh --force` |
| Update history | `journalctl -u edith-update --since today` |
| Pause auto-updates | `sudo systemctl disable --now edith-update.timer` |
| Restart | `docker compose restart` |
| Change password | `python3 -m edith hash-password`, put the result in `.env` in single quotes, then `docker compose up -d` |
| Stop everything | `docker compose down` |

## Where things live

- Code: `/opt/edith` (git checkout of `main`). Don't edit files there: the updater only
  fast-forwards and stops on local changes.
- Settings and secrets: `/opt/edith/.env` (not in git).
- Cases: `/opt/edith/data/edith.db`. Back it up with `.env`; the code is on GitHub.
- GeoCLIP weights: the `edith-cache` Docker volume (about 1.7 GB).
