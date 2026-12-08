#!/usr/bin/env bash
# One-command demo: run one EDITH search and print the card.
#
#   ./scripts/try.sh torvalds
#   ./scripts/try.sh someone@example.com --depth 1
#
# Uses a Python that can already import edith_engine; otherwise makes engine/.venv and
# installs the engine into it (pip install -e ".[dev]"), then runs
# `python -m edith_engine.cli "$@"`. Set PYTHON=/path/to/python3 to pick the interpreter.
set -euo pipefail

ENGINE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="$ENGINE/.venv"
VPY="$VENV/bin/python"

if [ "$#" -eq 0 ]; then
  echo "usage: $0 <username|email|phone|name> [cli flags]" >&2
  echo "   eg: $0 torvalds" >&2
  exit 64
fi

# A Python 3.11+ that starts and can load its own standard library.
usable() {
  "$1" -c 'import sys, encodings; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

has_engine() {
  "$1" -c 'import edith_engine.cli' >/dev/null 2>&1
}

find_python() {
  local c
  for c in "${PYTHON:-}" python3.13 python3.12 python3.11 python3; do
    [ -n "$c" ] || continue
    if command -v "$c" >/dev/null 2>&1 && usable "$c"; then
      command -v "$c"
      return 0
    fi
  done
  return 1
}

# A venv that exists but whose interpreter can't find its standard library: the usual
# cause is a relocated Python build (venvs copy a path that no longer points at lib/).
broken_venv() {
  local home="" guess=""
  [ -f "$VENV/pyvenv.cfg" ] && home="$(sed -n 's/^home *= *//p' "$VENV/pyvenv.cfg" | head -n 1)"
  for d in "${home%/bin}" "$HOME"/.local/opt/python3.*; do
    if [ -n "$d" ] && compgen -G "$d/lib/python3.*/os.py" >/dev/null; then guess="$d"; break; fi
  done
  cat >&2 <<EOF
EDITH: the Python in $VENV can't start (it can't find its standard library).
This happens with a relocated Python build, where venvs don't work.

Fix: remove the venv, point PYTHONHOME at the folder your Python is installed in
(the one that holds lib/python3.x/), and use the .pydeps pattern from the README:

  rm -rf "$VENV"
  export PYTHONHOME="${guess:-/path/to/python-install}"
  export PYTHONPATH="$ENGINE/src:$ENGINE/.pydeps"
  python3 -m pip install --target "$ENGINE/.pydeps" pydantic httpx phonenumbers
  $0 $*
EOF
  exit 2
}

# 1. The project venv, if it already works and has the engine.
if [ -x "$VPY" ] && usable "$VPY" && has_engine "$VPY"; then
  exec "$VPY" -m edith_engine.cli "$@"
fi

# 2. Any Python that can already import the engine (global install, PYTHONPATH/.pydeps).
if PY="$(find_python)" && has_engine "$PY"; then
  exec "$PY" -m edith_engine.cli "$@"
fi

# 3. A venv that's there but broken: explain instead of failing cryptically.
if [ -e "$VPY" ] && ! usable "$VPY"; then
  broken_venv "$@"
fi

# 3b. A .pydeps install from an earlier fallback run.
DEPS="$ENGINE/.pydeps"
if [ -n "${PY:-}" ] && [ -d "$DEPS" ] &&
   PYTHONPATH="$DEPS:$ENGINE/src" has_engine "$PY"; then
  PYTHONPATH="$DEPS:$ENGINE/src" exec "$PY" -m edith_engine.cli "$@"
fi

# 4. Make the venv if needed, install the engine, run.
if [ ! -x "$VPY" ]; then
  if [ -z "${PY:-}" ]; then
    echo "EDITH: needs Python 3.11 or newer. Install it, or set PYTHON=/path/to/python3." >&2
    exit 69
  fi
  echo "EDITH: first run, creating $VENV with $PY" >&2
  if ! "$PY" -m venv "$VENV" || ! usable "$VPY"; then
    rm -rf "$VENV"
    # Relocated Python builds cannot make a venv (venv copies a stale prefix).
    # Install into .pydeps and run with PYTHONPATH instead of failing.
    echo "EDITH: venv is not usable with this Python; falling back to $DEPS" >&2
    HOME_PREFIX="${PYTHONHOME:-$("$PY" -c 'import sys; print(sys.base_prefix)' 2>/dev/null || true)}"
    if [ -n "$HOME_PREFIX" ]; then export PYTHONHOME="$HOME_PREFIX"; fi
    "$PY" -m pip install --quiet --disable-pip-version-check --target "$DEPS" "${ENGINE}[dev]" \
      || { echo "EDITH: could not install the engine. Try: $PY -m pip install --target '$DEPS' '$ENGINE[dev]'" >&2; exit 69; }
    PYTHONPATH="$DEPS:$ENGINE/src" exec "$PY" -m edith_engine.cli "$@"
  fi
fi

echo "EDITH: installing the engine into $VENV" >&2
"$VPY" -m pip install --quiet --disable-pip-version-check -e "${ENGINE}[dev]"
exec "$VPY" -m edith_engine.cli "$@"
