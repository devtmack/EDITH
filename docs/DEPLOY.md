# Deploying EDITH on Oracle Always Free

This puts EDITH on a free Oracle Cloud ARM server, reachable only at
https://osint.mackdesk.com through a Cloudflare Tunnel, with Cloudflare Access as a
second login in front of EDITH's own. The server has no open web ports: cloudflared
dials out to Cloudflare, and visitors come back in through that connection.

Cost: $0 if everything stays inside Oracle's Always Free limits and Cloudflare's free
plan. Oracle facts below are from Oracle's "Always Free Resources" page (checked
Dec 4, 2026); Cloudflare facts from Cloudflare's Tunnel docs (same day).

## What you end up with

- An Ubuntu 24.04 ARM server running two containers: EDITH and cloudflared.
- Both restart by themselves after a crash or a reboot.
- Every 15 minutes the server checks GitHub. When `main` has new commits, it pulls them
  and rebuilds EDITH. Merging a PR is how you deploy.
- Your settings and secrets live only in `/opt/edith/.env` on the server.

## 1. Oracle account (yours to do)

Sign up at oracle.com/cloud/free. Things that matter during signup:

- **Home region.** Always Free servers can only be created in your home region, and
  you pick it once. Choose one near you, for example US East (Ashburn). Avoid South
  Korea North (Chuncheon): Oracle says Always Free A1 servers can't be made there.
- **Card.** Oracle asks for a card to verify you. Staying on Always Free resources is
  what keeps the bill at $0. If you later upgrade to Pay As You Go, anything you create
  outside the free limits gets billed, so set a budget alert if you do.
- After the 30-day trial, Always Free resources keep running. Oracle disables and then
  deletes A1 servers if you have more A1 than the free allowance when the trial ends,
  so stay within the size below from the start.

## 2. Create the server

In the Oracle console: Compute, Instances, Create instance.

- **Image:** Canonical Ubuntu 24.04. With the Ampere shape picked, Oracle shows the
  ARM (aarch64) build.
- **Shape:** Ampere, VM.Standard.A1.Flex, **2 OCPUs and 12 GB memory**. That is the
  whole Always Free A1 allowance now. Oracle lowered it in mid-2026, so older guides
  that say 4 OCPUs and 24 GB are out of date. The shape should show the "Always Free-eligible" tag.
- **Boot volume:** the default (about 50 GB) is plenty. You get 200 GB of free block
  storage in total.
- **Networking:** let it create a new virtual cloud network with a public subnet, and
  keep "Assign a public IPv4 address" on. You need it for SSH and for the server to
  reach the internet. Don't add any ingress rules: only SSH (port 22) is needed.
- **SSH keys:** let Oracle generate a key pair and download the private key, or paste
  your own public key.

If you get "Out of host capacity", Oracle says it means a temporary lack of free ARM
servers in your region: try another availability domain in the same form, or wait a
while and try again.

## 3. Log in and run the setup script

```bash
chmod 600 ~/Downloads/ssh-key-*.key
ssh -i ~/Downloads/ssh-key-*.key ubuntu@<server public IP>

curl -fsSL https://raw.githubusercontent.com/devtmack/EDITH/main/deploy/setup.sh -o setup.sh
less setup.sh          # read it first
bash setup.sh
```

The script:

1. Installs Docker, Docker Compose and git from Ubuntu's own packages.
2. Clones EDITH into `/opt/edith`.
3. Creates `/opt/edith/.env` from `.env.example` with a random secret key and
   `EDITH_COOKIE_SECURE=true`, readable only by you.
4. Asks you to choose your EDITH password (12+ characters) and stores only its hash.
5. Asks for the Cloudflare Tunnel token. Press Enter to skip if you haven't made the
   tunnel yet (step 5 below); add it later as `TUNNEL_TOKEN='...'` in `.env`.
6. Builds the EDITH image (the first build downloads PyTorch, a few minutes). This
   works with or without the tunnel token.
7. Installs the 15-minute update timer.
8. Starts EDITH (and the tunnel, if it has a token).

Running it again is safe: it skips what is already done.

Log out and back in once after it finishes, so `docker` works without `sudo`.

Optional keys (Gemini, Anthropic, HIBP and so on) go in `/opt/edith/.env`. Put values
in single quotes. Then run `cd /opt/edith && docker compose up -d`. Until the tunnel
token is in `.env`, run `docker compose up -d edith` instead, so the tunnel doesn't
start without a token (the update timer already does this).

## 4. Cloudflare Access (do this before the hostname goes live)

Access is the second login: Cloudflare checks who you are before a request ever
reaches the server. Setting it up first means EDITH is never on the internet without it.

In the Cloudflare dashboard, go to Zero Trust, then Access, Applications, Add an
application, Self-hosted:

- **Application domain:** subdomain `osint`, domain `mackdesk.com`.
- **Session duration:** 24 hours is a good start.
- **Policy:** action Allow, include "Emails" with only your own email address.
- **Login method:** one-time PIN (Cloudflare emails you a code) works with no setup;
  Google login works too if you add it under Settings, Authentication.

## 5. Cloudflare Tunnel

Zero Trust, Networks, Tunnels, Create a tunnel, type Cloudflared, name it `edith`.

- On the install screen, choose Docker and copy only the long token after `--token`.
  Treat it like a password: anyone with it can run your tunnel.
- **Public hostname** (newer dashboards call it a published application route):
  subdomain `osint`, domain `mackdesk.com`, service type `HTTP`,
  URL `127.0.0.1:8000`. Cloudflare adds the DNS record for you.

On the server:

```bash
cd /opt/edith
nano .env              # add the line: TUNNEL_TOKEN='paste-token-here'
docker compose up -d
docker compose logs cloudflared | tail   # should say "Registered tunnel connection"
```

Open https://osint.mackdesk.com: Cloudflare's login first, then EDITH's.

(The Cloudflare connector in Claude can make the tunnel, the hostname and the Access
app through Cloudflare's API instead of the dashboard. It only does that after you say
yes.)

## 6. Oracle's idle-server rule

Oracle may reclaim Always Free servers it considers idle. An A1 server counts as idle
when, over 7 days, all three of these hold:

- CPU use at the 95th percentile is under 20%,
- network use is under 20%,
- memory use is under 20% (for A1, that is under about 2.4 GB of the 12 GB).

All three have to be low for it to count as idle. EDITH on its own won't keep any of
them up: it mostly sits waiting for you. In CI on an ARM machine, Docker counted the
running server at about 0.6 GB of memory with GeoCLIP loaded (the model's weights are
memory-mapped from disk, so they show up as file cache, not used memory), and CPU and
network are near zero between searches. So assume Oracle could reclaim the server
after a quiet week.

Oracle's page does not say that upgrading to Pay As You Go exempts a server from this
rule, so don't count on that. This setup adds nothing that burns CPU or holds memory
just to look busy, since that would be working around Oracle's rule.

If the server does get reclaimed, the code is on GitHub and a new server is one setup
run away. What would be lost is the case database and your `.env`, so copy them off
now and then:

```bash
scp -i ~/Downloads/ssh-key-*.key ubuntu@<server IP>:/opt/edith/data/edith.db ./edith-backup.db
scp -i ~/Downloads/ssh-key-*.key ubuntu@<server IP>:/opt/edith/.env ./edith-backup.env
```

## Everyday commands

All from `/opt/edith` on the server.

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

Ubuntu's cloud images install security updates on their own. Reboot now and then with
`sudo reboot`; EDITH comes back on its own.

## Where things live

- Code: `/opt/edith` (a git checkout of `main`). Don't edit files there: the updater
  only fast-forwards and stops if it finds local changes.
- Settings and secrets: `/opt/edith/.env` (not in git).
- Cases: `/opt/edith/data/edith.db`.
- GeoCLIP's downloaded weights: the `edith-cache` Docker volume (about 1.7 GB).

## Speed

Measured on a 4-core ARM machine in CI: GeoCLIP took about 11 seconds a photo once
loaded. The free server has 2 cores, so expect roughly twice that. Compose loads GeoCLIP
when EDITH starts (`EDITH_GEOCLIP_PRELOAD`) so the first photo doesn't also wait for the
model to load. The Docker image is about 1.6 GB.
