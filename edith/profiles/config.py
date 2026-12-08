"""Settings for the profile store, read from the environment (and .env).

Kept apart from edith.config.Settings so the store plugs in without changing the
core settings. With no key set the store stays off: EDITH never makes up a key and
never writes profiles unencrypted.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from ..config import _load_dotenv
from .crypto import ProfileKeyError, decode_key


@dataclass(frozen=True)
class ProfileSettings:
    db_path: str = "data/profiles.db"
    key: str = ""  # base64 master key; never logged
    default_region: str = "US"

    @classmethod
    def from_env(cls, env_file: str | None = ".env") -> ProfileSettings:
        if env_file:
            _load_dotenv(Path(env_file))
        e = os.environ.get
        key = e("EDITH_PROFILE_KEY") or ""
        key_file = e("EDITH_PROFILE_KEY_FILE") or ""
        if not key and key_file:
            try:
                key = Path(key_file).read_text(encoding="utf-8").strip()
            except OSError as err:
                raise ProfileKeyError(f"can't read EDITH_PROFILE_KEY_FILE: {err.strerror}") from None
        main_db = e("EDITH_DB_PATH") or "data/edith.db"
        default_path = str(Path(main_db).with_name("profiles.db"))
        return cls(
            db_path=e("EDITH_PROFILE_DB_PATH") or default_path,
            key=key,
            default_region=(e("EDITH_DEFAULT_REGION") or "US").upper(),
        )

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    def master_key(self) -> bytes:
        return decode_key(self.key)

    def __repr__(self) -> str:  # keep the key out of logs and tracebacks
        return f"ProfileSettings(db_path={self.db_path!r}, key={'set' if self.key else 'unset'})"
