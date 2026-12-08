#!/usr/bin/env bash
# Pulls the newest main from GitHub and rebuilds EDITH if anything changed.
# Run by edith-update.timer every 15 minutes, as the user who ran setup.sh.
# By hand: /opt/edith/deploy/update.sh (add sudo if you aren't in the docker group yet).
# Pass --force to rebuild even when nothing changed.
set -euo pipefail

DIR="${EDITH_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
BRANCH="${EDITH_BRANCH:-main}"
cd "$DIR"

exec 9>"${XDG_RUNTIME_DIR:-/tmp}/edith-update.lock"
flock -n 9 || { echo "Another update is running."; exit 0; }

git fetch --quiet origin "$BRANCH"
local_rev="$(git rev-parse HEAD)"
remote_rev="$(git rev-parse "origin/$BRANCH")"

if [ "$local_rev" = "$remote_rev" ] && [ "${1:-}" != "--force" ]; then
  exit 0
fi

echo "Updating $local_rev -> $remote_rev"
# Only fast-forwards: if someone edited files on the server, stop instead of overwriting.
git merge --ff-only "origin/$BRANCH"

docker compose build edith
# The tunnel only starts once its token is in .env; without one cloudflared would
# restart in a loop.
if grep -Eq "^TUNNEL_TOKEN=['\"]?[^'\"[:space:]]" .env; then
  docker compose up -d --remove-orphans
else
  docker compose up -d --remove-orphans edith
fi
docker image prune -f >/dev/null
echo "Now on $(git rev-parse --short HEAD)"
