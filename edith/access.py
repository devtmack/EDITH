"""Cloudflare Access check for the engine.

The website (Cloudflare Pages) calls the engine at its own hostname, which a
Cloudflare Access application protects with a service token. Access then adds a
signed JWT (the Cf-Access-Jwt-Assertion header) to every request it lets
through. The engine checks that JWT itself, so a request that reached it any
other way (a misrouted tunnel hostname, someone on the server's network) is
refused even if it carries a valid EDITH session cookie.

Off when EDITH_ACCESS_TEAM_DOMAIN or EDITH_ACCESS_AUD is empty (local dev, tests).
"""

from __future__ import annotations

import logging

import jwt

log = logging.getLogger("edith.access")
HEADER = "cf-access-jwt-assertion"


class AccessDenied(Exception):
    pass


class AccessVerifier:
    def __init__(self, team_domain: str, aud: str, jwks_client: jwt.PyJWKClient | None = None):
        team = team_domain.strip().removeprefix("https://").rstrip("/")
        self.issuer = f"https://{team}"
        self.aud = aud.strip()
        self._jwks = jwks_client or jwt.PyJWKClient(f"{self.issuer}/cdn-cgi/access/certs", cache_keys=True, lifespan=3600)

    def verify(self, token: str | None) -> dict:
        if not token:
            raise AccessDenied("No Cloudflare Access token")
        try:
            key = self._jwks.get_signing_key_from_jwt(token).key
            return jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self.aud,
                issuer=self.issuer,
                options={"require": ["exp", "iat", "aud", "iss"]},
                leeway=30,
            )
        except (jwt.PyJWTError, jwt.PyJWKClientError) as e:
            log.info("refused Access token: %s", e)
            raise AccessDenied("Cloudflare Access token is not valid") from None
