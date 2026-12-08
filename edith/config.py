"""Settings, read from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, never overrides real env vars."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(value: str | None, default: int) -> int:
    try:
        return int(value) if value not in (None, "") else default
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    username: str = "tyler"
    password_hash: str = ""
    secret_key: str = ""
    db_path: str = "data/edith.db"
    cookie_secure: bool = False
    workers: int = 2
    proxy: str | None = None
    maigret_top_sites: int = 1000
    maigret_timeout: int = 10
    maigret_enrich: bool = True
    auto_pivot: bool = True
    auto_pivot_max: int = 3
    holehe_password_recovery: bool = False
    holehe_timeout: int = 15
    holehe_concurrency: int = 8
    holehe_retries: int = 2
    holehe_time_budget: int = 240
    hibp_api_key: str | None = None
    xposedornot_enabled: bool = True
    default_region: str = "US"
    github_token: str | None = None
    twilio_account_sid: str | None = None
    twilio_auth_token: str | None = None
    twilio_caller_name: bool = False
    access_team_domain: str = ""
    access_aud: str = ""

    @classmethod
    def from_env(cls, env_file: str | None = ".env") -> "Settings":
        if env_file:
            _load_dotenv(Path(env_file))
        e = os.environ.get
        return cls(
            username=e("EDITH_USERNAME") or "tyler",
            password_hash=e("EDITH_PASSWORD_HASH") or "",
            secret_key=e("EDITH_SECRET_KEY") or "",
            db_path=e("EDITH_DB_PATH") or "data/edith.db",
            cookie_secure=_bool(e("EDITH_COOKIE_SECURE")),
            workers=max(1, _int(e("EDITH_WORKERS"), 2)),
            proxy=e("EDITH_PROXY") or None,
            maigret_top_sites=max(1, _int(e("EDITH_MAIGRET_TOP_SITES"), 1000)),
            maigret_timeout=max(1, _int(e("EDITH_MAIGRET_TIMEOUT"), 10)),
            maigret_enrich=_bool(e("EDITH_MAIGRET_ENRICH"), default=True),
            auto_pivot=_bool(e("EDITH_AUTO_PIVOT"), default=True),
            auto_pivot_max=max(0, _int(e("EDITH_AUTO_PIVOT_MAX"), 3)),
            holehe_password_recovery=_bool(e("EDITH_HOLEHE_PASSWORD_RECOVERY")),
            holehe_timeout=max(1, _int(e("EDITH_HOLEHE_TIMEOUT"), 15)),
            holehe_concurrency=max(1, _int(e("EDITH_HOLEHE_CONCURRENCY"), 8)),
            holehe_retries=max(0, _int(e("EDITH_HOLEHE_RETRIES"), 2)),
            holehe_time_budget=max(10, _int(e("EDITH_HOLEHE_TIME_BUDGET"), 240)),
            hibp_api_key=e("HIBP_API_KEY") or None,
            xposedornot_enabled=_bool(e("EDITH_XPOSEDORNOT"), default=True),
            default_region=(e("EDITH_DEFAULT_REGION") or "US").upper(),
            github_token=e("GITHUB_TOKEN") or None,
            twilio_account_sid=e("TWILIO_ACCOUNT_SID") or None,
            twilio_auth_token=e("TWILIO_AUTH_TOKEN") or None,
            twilio_caller_name=_bool(e("TWILIO_CALLER_NAME")),
            access_team_domain=e("EDITH_ACCESS_TEAM_DOMAIN") or "",
            access_aud=e("EDITH_ACCESS_AUD") or "",
        )

    @property
    def access_on(self) -> bool:
        return bool(self.access_team_domain and self.access_aud)

    def problems(self) -> list[str]:
        """Config errors that must be fixed before the app will start."""
        out = []
        if not self.password_hash:
            out.append("EDITH_PASSWORD_HASH is not set (run: python -m edith hash-password)")
        if len(self.secret_key) < 32:
            out.append("EDITH_SECRET_KEY is missing or shorter than 32 characters")
        if bool(self.access_team_domain) != bool(self.access_aud):
            out.append("Set both EDITH_ACCESS_TEAM_DOMAIN and EDITH_ACCESS_AUD, or neither")
        return out
