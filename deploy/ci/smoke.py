"""CI check against a running EDITH: health, login refused without a password, login works with one.

Usage: python deploy/ci/smoke.py http://127.0.0.1:8000 <username> <password>
Standard library only, so it runs on the CI host without installing EDITH.
"""

from __future__ import annotations

import http.cookiejar
import re
import sys
import urllib.error
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def main(base: str, username: str, password: str) -> int:
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect)

    def get(path: str):
        try:
            r = opener.open(base + path, timeout=15)
            return r.status, r.read().decode(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(), e.headers

    def post(path: str, fields: dict):
        data = urllib.parse.urlencode(fields).encode()
        try:
            r = opener.open(urllib.request.Request(base + path, data=data), timeout=30)
            return r.status, r.read().decode(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(), e.headers

    status, body, _ = get("/healthz")
    assert status == 200 and '"ok"' in body, f"healthz: {status} {body[:200]}"

    status, _, headers = get("/")
    assert status in (302, 303, 307) and "/login" in headers.get("location", ""), f"/ without login: {status}"

    status, body, _ = get("/login")
    m = re.search(r'name="csrf"\s+value="([^"]+)"', body) or re.search(r'value="([^"]+)"\s+name="csrf"', body)
    assert status == 200 and m, "login page has no csrf field"
    csrf = m.group(1)

    status, _, _ = post("/login", {"username": username, "password": password + "x", "csrf": csrf})
    assert status == 401, f"wrong password gave {status}"

    status, _, headers = post("/login", {"username": username, "password": password, "csrf": csrf})
    assert status == 303 and headers.get("location") == "/", f"login gave {status}"

    status, body, _ = get("/")
    assert status == 200 and "EDITH" in body, f"home after login: {status}"
    print("smoke test passed: healthz, login wall, wrong password refused, login works")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))
