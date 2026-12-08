"""CI check: deploy/setup.sh works on a new server before the tunnel token exists.

Runs setup.sh in a pseudo-terminal against a copy of this repo, with sudo, apt-get,
systemctl, curl and docker replaced by small stand-ins. The docker stand-in logs each
call and, for every `docker compose` call, runs the real `docker compose config -q`
in the same folder, so a compose file that can't load fails here.

Checks two runs:
  1. Enter pressed at the token prompt: the image builds (after .env exists, with no
     token) and only EDITH starts.
  2. A fake token pasted: compose passes it to cloudflared, and both services start.

Usage: python3 deploy/ci/setup_check.py    (needs Docker Compose; no daemon needed)
Standard library only. Uses a made-up token, never a real one.
"""

from __future__ import annotations

import json
import os
import pty
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PASSWORD = "ci-password-not-secret"
FAKE_TOKEN = "not-a-real-token-ci-only"

STUBS = {
    # Run docker for real (through our docker stand-in); swallow everything else.
    "sudo": '#!/bin/sh\ncase "$1" in docker) shift; exec docker "$@";; tee) cat >/dev/null;; esac\nexit 0\n',
    "apt-get": "#!/bin/sh\nexit 0\n",
    "systemctl": "#!/bin/sh\nexit 0\n",
    "usermod": "#!/bin/sh\nexit 0\n",
    "curl": "#!/bin/sh\nexit 0\n",
    # setup.sh refuses to run as root; CI containers may be root.
    "id": '#!/bin/sh\n[ "$1" = -u ] && { echo 1000; exit 0; }\nexec /usr/bin/id "$@"\n',
    "docker": (
        "#!/bin/sh\n"
        'env_state=no; [ -f .env ] && env_state=yes\n'
        'echo "docker $* | env=$env_state" >> "$SETUP_CHECK_LOG"\n'
        'if [ "$1" = compose ]; then\n'
        '  "$REAL_DOCKER" compose config -q 2>>"$SETUP_CHECK_LOG" || { echo "COMPOSE_LOAD_FAILED" >> "$SETUP_CHECK_LOG"; exit 1; }\n'
        "fi\n"
        "exit 0\n"
    ),
}


def run_setup(answers: list[tuple[bytes, bytes]]) -> tuple[Path, list[str], str]:
    """Runs setup.sh in a fresh copy of the repo, answering prompts in order."""
    tmp = Path(tempfile.mkdtemp(prefix="edith-setup-"))
    app = tmp / "edith"
    shutil.copytree(REPO, app, ignore=shutil.ignore_patterns(".env", "data", "__pycache__", ".venv", "venv"))
    stubs = tmp / "bin"
    stubs.mkdir()
    for name, body in STUBS.items():
        (stubs / name).write_text(body)
        (stubs / name).chmod(0o755)
    log = tmp / "calls.log"
    log.touch()

    env = dict(os.environ)
    env.update(
        PATH=f"{stubs}:{env['PATH']}",
        REAL_DOCKER=shutil.which("docker") or "docker",
        SETUP_CHECK_LOG=str(log),
        EDITH_DIR=str(app),
        USER=env.get("USER", "runner"),
    )
    env.pop("TUNNEL_TOKEN", None)

    pid, fd = pty.fork()
    if pid == 0:  # child: the pty is its terminal, so setup.sh's </dev/tty reads work
        os.chdir(tmp)
        os.execvpe("bash", ["bash", str(app / "deploy" / "setup.sh")], env)

    out = b""
    pending = list(answers)
    deadline = time.monotonic() + 120
    while True:
        if time.monotonic() > deadline:
            os.kill(pid, 9)
            raise SystemExit("setup.sh timed out:\n" + out.decode(errors="replace"))
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        out += chunk
        while pending and pending[0][0] in out:
            prompt, answer = pending.pop(0)
            out = out.replace(prompt, b"<" + prompt + b">", 1)  # don't match it twice
            time.sleep(0.2)  # getpass flushes input when it turns echo off
            os.write(fd, answer + b"\n")
    _, status = os.waitpid(pid, 0)
    text = out.decode(errors="replace")
    if os.waitstatus_to_exitcode(status) != 0:
        raise SystemExit(f"setup.sh failed:\n{text}\n--- calls:\n{log.read_text()}")
    return app, log.read_text().splitlines(), text


def compose_env(app: Path, service: str) -> dict:
    cfg = subprocess.run(
        ["docker", "compose", "config", "--format", "json"], cwd=app, check=True, capture_output=True, text=True
    )
    return json.loads(cfg.stdout)["services"][service].get("environment", {})


def check(cond: bool, msg: str, calls: list[str]) -> None:
    if not cond:
        raise SystemExit(f"FAIL: {msg}\n--- calls:\n" + "\n".join(calls))
    print(f"ok: {msg}")


def main() -> int:
    pw = [(b"Password:", PASSWORD.encode()), (b"Again:", PASSWORD.encode())]

    # 1. New server, no tunnel yet: press Enter at the token prompt.
    app, calls, _ = run_setup(pw + [(b"Nothing shows while you paste", b"")])
    check(not any("COMPOSE_LOAD_FAILED" in c for c in calls), "compose loads with no tunnel token", calls)
    build = [c for c in calls if c.startswith("docker compose build edith")]
    check(len(build) == 1 and build[0].endswith("env=yes"), "image builds after .env exists", calls)
    check(any(c.startswith("docker compose up -d edith ") for c in calls), "only EDITH starts", calls)
    check(not any(c.startswith("docker compose up -d |") for c in calls), "tunnel not started", calls)
    check(compose_env(app, "cloudflared").get("TUNNEL_TOKEN", "") == "", "no token passed to cloudflared", calls)

    # 2. Token pasted during setup: the tunnel gets it from .env.
    app, calls, out = run_setup(pw + [(b"Nothing shows while you paste", FAKE_TOKEN.encode())])
    check(FAKE_TOKEN not in out, "token not echoed while pasting", calls)
    check(not any("COMPOSE_LOAD_FAILED" in c for c in calls), "compose loads with a token", calls)
    check(any(c.startswith("docker compose up -d |") for c in calls), "EDITH and the tunnel start", calls)
    check(compose_env(app, "cloudflared").get("TUNNEL_TOKEN") == FAKE_TOKEN, "cloudflared gets the token from .env", calls)
    return 0


if __name__ == "__main__":
    sys.exit(main())
