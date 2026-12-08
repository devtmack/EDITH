#!/usr/bin/env bash
# One-time setup of EDITH on a fresh Ubuntu 24.04 server (Oracle Ampere A1, ARM).
# Run as the default "ubuntu" user, from anywhere:
#   curl -fsSL https://raw.githubusercontent.com/devtmack/EDITH/main/deploy/setup.sh -o setup.sh
#   less setup.sh        # read it first
#   bash setup.sh
# Safe to run again: it skips what is already done.
set -euo pipefail

REPO_URL="${EDITH_REPO_URL:-https://github.com/devtmack/EDITH.git}"
BRANCH="${EDITH_BRANCH:-main}"
DIR="${EDITH_DIR:-/opt/edith}"
APP_UID=10001   # the user the container runs as (see Dockerfile)

say() { printf '\n== %s\n' "$*"; }

if [ "$(id -u)" -eq 0 ]; then
  echo "Run this as your normal user (ubuntu), not root. It uses sudo where needed." >&2
  exit 1
fi

say "Installing Docker, Compose and git from Ubuntu's own packages"
sudo apt-get update -y
sudo apt-get install -y docker.io docker-compose-v2 git python3
sudo systemctl enable --now docker
# Lets the update timer (which runs as you, not root) talk to Docker.
sudo usermod -aG docker "$USER"

say "Getting the code into $DIR"
if [ ! -d "$DIR/.git" ]; then
  sudo mkdir -p "$DIR"
  sudo chown "$USER:$USER" "$DIR"
  git clone --branch "$BRANCH" "$REPO_URL" "$DIR"
else
  echo "Already there, leaving it as is."
fi
cd "$DIR"

say "Making the data folder (the container writes here as uid $APP_UID)"
mkdir -p data
sudo chown -R "$APP_UID:$APP_UID" data

# Sets KEY=value in .env. Values are single-quoted so Docker Compose leaves the
# "$" characters in the password hash alone; EDITH strips the quotes when it reads them.
set_env() {
  python3 - "$1" "$2" <<'PY'
import pathlib, re, sys
key, value = sys.argv[1], sys.argv[2]
p = pathlib.Path(".env")
lines = p.read_text().splitlines()
new = f"{key}='{value}'"
for i, line in enumerate(lines):
    if re.match(rf"\s*{re.escape(key)}\s*=", line):
        lines[i] = new
        break
else:
    lines.append(new)
p.write_text("\n".join(lines) + "\n")
PY
}

get_env() { grep -E "^$1=" .env | head -n1 | cut -d= -f2- | tr -d "'\""; }

if [ ! -f .env ]; then
  say "Creating .env (your settings and secrets; never committed)"
  cp .env.example .env
  chmod 600 .env
  set_env EDITH_SECRET_KEY "$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
  set_env EDITH_COOKIE_SECURE true
  set_env EDITH_DB_PATH /data/edith.db
fi

if [ -z "$(get_env EDITH_PASSWORD_HASH)" ]; then
  say "Choose your EDITH password (12+ characters)"
  # Same scrypt hash as "python -m edith hash-password"; edith/auth.py only needs the standard library.
  hash="$(python3 -c 'import sys; sys.path.insert(0, "."); from edith.__main__ import main; sys.exit(main(["hash-password"]))' </dev/tty | tail -n1)"
  case "$hash" in scrypt\$*) set_env EDITH_PASSWORD_HASH "$hash" ;; *) echo "No hash made, run setup again." >&2; exit 1 ;; esac
fi

if [ -z "$(get_env TUNNEL_TOKEN)" ]; then
  say "Cloudflare Tunnel token"
  echo "Paste the tunnel token (docs/DEPLOY.md, step 6). Nothing shows while you paste."
  echo "Press Enter on an empty line to skip and add it to $DIR/.env later."
  read -r -s token </dev/tty || token=""
  echo
  if [ -n "$token" ]; then set_env TUNNEL_TOKEN "$token"; fi
fi

# Builds after .env exists: compose.yaml reads .env, so building first would fail on a
# new server. Works with or without a tunnel token.
say "Building the EDITH image (first build downloads PyTorch, a few minutes)"
sudo docker compose build edith

say "Installing the auto-update timer (checks GitHub every 15 minutes)"
sed -e "s#@DIR@#$DIR#g" -e "s#@USER@#$USER#g" deploy/systemd/edith-update.service | sudo tee /etc/systemd/system/edith-update.service >/dev/null
sudo cp deploy/systemd/edith-update.timer /etc/systemd/system/edith-update.timer
sudo systemctl daemon-reload
sudo systemctl enable --now edith-update.timer

if [ -n "$(get_env TUNNEL_TOKEN)" ]; then
  say "Starting EDITH and the tunnel"
  sudo docker compose up -d
else
  say "Starting EDITH only (no tunnel token yet)"
  sudo docker compose up -d edith
fi

for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8000/healthz >/dev/null 2>&1; then
    say "EDITH is up on 127.0.0.1:8000"
    break
  fi
  sleep 2
done
sudo docker compose ps
echo
echo "Done. Containers restart on their own after a reboot or crash."
echo "Logs: cd $DIR && sudo docker compose logs -f"
