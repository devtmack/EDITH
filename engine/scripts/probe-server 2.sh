#!/usr/bin/env bash
# Read-only capability probe for the EDITH server.
# Run with:  ssh tmack@192.168.50.4 'bash -s' < scripts/probe-server.sh
# Changes nothing. Prints everything needed to size the engine deployment.

set -u

section() { printf '\n===== %s =====\n' "$1"; }

section host
hostname
uname -srm
uptime
[ -f /etc/os-release ] && . /etc/os-release && echo "$PRETTY_NAME"

section cpu
nproc 2>/dev/null
lscpu 2>/dev/null | grep -E 'Model name|^CPU\(s\)|Thread|Core|Socket|MHz' | head -8
grep -m1 -o 'avx[0-9a-z_]*' /proc/cpuinfo 2>/dev/null | tr '\n' ' '; echo

section memory
free -h 2>/dev/null
echo "swap:"; swapon --show 2>/dev/null | head -3

section disk
df -h --output=source,size,used,avail,pcent,target 2>/dev/null | grep -vE 'tmpfs|loop' | head -12
lsblk -d -o NAME,SIZE,MODEL 2>/dev/null | head -10

section gpu
if command -v nvidia-smi >/dev/null 2>&1; then nvidia-smi --query-gpu=name,memory.total --format=csv; else
  lspci 2>/dev/null | grep -iE 'vga|3d|display' || echo "no discrete GPU reported"
fi

section docker
if command -v docker >/dev/null 2>&1; then
  docker --version
  docker compose version 2>/dev/null
  echo "-- containers --"; docker ps --format '{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}' 2>/dev/null
  echo "-- images --"; docker images --format '{{.Repository}}:{{.Tag}}\t{{.Size}}' 2>/dev/null | head -15
  echo "-- volumes --"; docker volume ls --format '{{.Name}}' 2>/dev/null | head -15
  echo "-- disk used by docker --"; docker system df 2>/dev/null
else
  echo "docker not installed"
fi

section runtimes
command -v python3 >/dev/null && python3 --version
command -v node >/dev/null && node --version
command -v git >/dev/null && git --version
command -v uv >/dev/null && uv --version
command -v poetry >/dev/null && poetry --version

section edith
ls -la /opt 2>/dev/null | head -10
for d in /opt/edith /opt/flowsint; do
  if [ -d "$d" ]; then
    echo "-- $d --"
    git -C "$d" log --oneline -3 2>/dev/null
    git -C "$d" status -sb 2>/dev/null | head -5
    du -sh "$d" 2>/dev/null
  fi
done

section storage-and-db
for f in /opt/edith/data/*.db; do [ -f "$f" ] && ls -lh "$f"; done 2>/dev/null

section network
ss -tlnp 2>/dev/null | head -20

section services
systemctl list-timers --all 2>/dev/null | head -8
systemctl is-active docker 2>/dev/null

section done
echo "probe complete"
