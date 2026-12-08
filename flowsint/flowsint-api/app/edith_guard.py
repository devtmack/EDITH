"""EDITH's locks on the Flowsint API.

EDITH is private and for one owner. Flowsint is built for teams, so this module
closes what EDITH doesn't want open, in one place, to keep the patch to upstream
code to one line in app/main.py:

- Cloudflare Access: with EDITH_ACCESS_TEAM_DOMAIN and EDITH_ACCESS_AUD set, every
  request except /health must carry a valid Cf-Access-Jwt-Assertion for that app, so
  a request that reached the API any other way is refused.
- Registration is closed. The owner's account is made on the server with
  `python -m app.edith_owner`. EDITH_ALLOW_REGISTER=1 reopens it (never in production).
- Login throttle: 5 wrong passwords in 300 seconds lock logins until the window
  passes (the same rule EDITH's own login used).
- Sign-ins last 12 hours, not Flowsint's 60.
- The AI chat (/api/chats) is off: it sends sketch data to an outside model.
  EDITH_ALLOW_CHAT=1 turns it back on.
- No /docs, /redoc or /openapi.json.
- Security headers on every answer.
"""

from __future__ import annotations

import logging
import os
import threading
import time

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from jose import jwt
from jose.exceptions import JOSEError

log = logging.getLogger("edith.guard")

ACCESS_HEADER = "cf-access-jwt-assertion"
SESSION_MINUTES = 12 * 60
HIDDEN = {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}
LOGIN_PATH = "/api/auth/token"
REGISTER_PATH = "/api/auth/register"
CHAT_PREFIX = "/api/chats"


def _on(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _deny(status: int, msg: str) -> JSONResponse:
    return JSONResponse({"detail": msg}, status_code=status)


class AccessDenied(Exception):
    pass


class AccessVerifier:
    """Checks a Cloudflare Access JWT (RS256): signature, issuer, audience, expiry."""

    def __init__(self, team_domain: str, aud: str, fetch_keys=None):
        team = team_domain.strip().removeprefix("https://").rstrip("/")
        self.issuer = f"https://{team}"
        self.aud = aud.strip()
        self._fetch = fetch_keys or self._fetch_certs
        self._keys: list[dict] = []
        self._at = 0.0
        self._lock = threading.Lock()

    def _fetch_certs(self) -> list[dict]:
        r = httpx.get(f"{self.issuer}/cdn-cgi/access/certs", timeout=10)
        r.raise_for_status()
        return list(r.json().get("keys") or [])

    def _key(self, kid: str) -> dict | None:
        with self._lock:
            for refresh in (False, True):
                if refresh or not self._keys or time.monotonic() - self._at > 3600:
                    self._keys, self._at = self._fetch(), time.monotonic()
                found = next((k for k in self._keys if k.get("kid") == kid), None)
                if found:
                    return found
        return None

    def verify(self, token: str | None) -> dict:
        if not token:
            raise AccessDenied("No Cloudflare Access token")
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256":
                raise AccessDenied("Cloudflare Access token is not valid")
            key = self._key(str(header.get("kid") or ""))
            if key is None:
                raise AccessDenied("Cloudflare Access token is not valid")
            return jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self.aud,
                issuer=self.issuer,
                options={
                    "require_exp": True,
                    "require_iat": True,
                    "require_aud": True,
                    "require_iss": True,
                    "leeway": 30,
                },
            )
        except (JOSEError, httpx.HTTPError, ValueError) as e:
            log.info("refused Access token: %s", type(e).__name__)
            raise AccessDenied("Cloudflare Access token is not valid") from None


class LoginThrottle:
    """After `limit` failures inside `window` seconds, refuse logins until the window passes."""

    def __init__(self, limit: int = 5, window: float = 300.0):
        self.limit, self.window = limit, window
        self._failures: list[float] = []
        self._lock = threading.Lock()

    def locked(self) -> bool:
        with self._lock:
            now = time.monotonic()
            self._failures = [t for t in self._failures if now - t < self.window]
            return len(self._failures) >= self.limit

    def fail(self) -> None:
        with self._lock:
            self._failures.append(time.monotonic())

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()


def access_verifier() -> AccessVerifier | None:
    team, aud = (
        os.getenv("EDITH_ACCESS_TEAM_DOMAIN", "").strip(),
        os.getenv("EDITH_ACCESS_AUD", "").strip(),
    )
    if bool(team) != bool(aud):
        raise RuntimeError(
            "Set both EDITH_ACCESS_TEAM_DOMAIN and EDITH_ACCESS_AUD, or neither"
        )
    return AccessVerifier(team, aud) if team else None


def install(
    app: FastAPI,
    verifier: AccessVerifier | None = None,
    throttle: LoginThrottle | None = None,
) -> None:
    from flowsint_core.core import auth as core_auth

    core_auth.ACCESS_TOKEN_EXPIRE_MINUTES = SESSION_MINUTES
    access = verifier if verifier is not None else access_verifier()
    throttle = throttle or LoginThrottle()
    app.state.edith_throttle = throttle
    if access is None:
        log.warning(
            "Cloudflare Access check is off (EDITH_ACCESS_TEAM_DOMAIN / EDITH_ACCESS_AUD not set)"
        )

    @app.middleware("http")
    async def edith_guard(request: Request, call_next):
        path = request.url.path.rstrip("/") or "/"
        if path in HIDDEN:
            return _deny(404, "Not Found")
        if path != "/health" and access is not None:
            try:
                access.verify(request.headers.get(ACCESS_HEADER))
            except AccessDenied as e:
                return _deny(403, str(e))
        if path == REGISTER_PATH and not _on("EDITH_ALLOW_REGISTER"):
            return _deny(403, "Sign-up is closed. EDITH has one owner.")
        if (path == CHAT_PREFIX or path.startswith(CHAT_PREFIX + "/")) and not _on(
            "EDITH_ALLOW_CHAT"
        ):
            return _deny(
                403,
                "The AI chat is off in EDITH: it would send case data to an outside model.",
            )
        login = path == LOGIN_PATH and request.method == "POST"
        if login and throttle.locked():
            return _deny(429, "Too many tries. Wait a few minutes.")
        response = await call_next(request)
        if login:
            if response.status_code == 200:
                throttle.reset()
            elif response.status_code in (400, 401, 422):
                throttle.fail()
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers.setdefault("Cache-Control", "no-store")
        if "text/event-stream" not in response.headers.get("content-type", ""):
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
            )
        return response
