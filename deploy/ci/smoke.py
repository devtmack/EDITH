"""CI check against a running EDITH engine: health, API refused without a login, wrong
password refused, login works, and a logged-in call succeeds.

Usage: python deploy/ci/smoke.py http://127.0.0.1:8000 <username> <password>
Standard library only, so it runs on the CI host without installing EDITH.
The engine must run without Cloudflare Access settings (EDITH_ACCESS_*) for this check.
"""

from __future__ import annotations

import http.cookiejar
import json
import sys
import urllib.error
import urllib.request


def main(base: str, username: str, password: str) -> int:
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    csrf = ""

    def call(method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base + path, data=data, method=method)
        req.add_header("accept", "application/json")
        if data is not None:
            req.add_header("content-type", "application/json")
        if csrf:
            req.add_header("x-csrf-token", csrf)
        try:
            r = opener.open(req, timeout=30)
            return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, raw.decode(errors="replace")

    status, body = call("GET", "/healthz")
    assert status == 200 and body.get("ok"), f"healthz: {status} {body}"

    status, _ = call("GET", "/api/cases")
    assert status == 401, f"/api/cases without login: {status}"

    status, body = call("GET", "/api/session")
    assert status == 200 and body.get("csrf") and body.get("user") is None, f"session: {status} {body}"
    csrf = body["csrf"]

    status, _ = call("POST", "/api/login", {"username": username, "password": password + "x"})
    assert status == 401, f"wrong password gave {status}"

    status, body = call("POST", "/api/login", {"username": username, "password": password})
    assert status == 200 and body.get("user") == username, f"login gave {status} {body}"
    csrf = body["csrf"]

    status, body = call("GET", "/api/cases")
    assert status == 200 and "cases" in body, f"/api/cases after login: {status}"
    print("smoke test passed: healthz, API needs login, wrong password refused, login works")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))
