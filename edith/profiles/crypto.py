"""Field encryption for the profile store.

One 32-byte master key (EDITH_PROFILE_KEY) is split with HKDF-SHA256 into:
- an AES-256-GCM key that encrypts every sensitive field, and
- an HMAC-SHA256 key for blind indexes, so EDITH can find "this email" without
  storing the email in the clear.

Each ciphertext is bound to where it lives (table, column, row) through GCM's
associated data, so a value copied into another row or column fails to decrypt
instead of being read as something it isn't.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VERSION = b"\x01"  # first byte of every ciphertext; bump when the scheme changes
NONCE_LEN = 12
KEY_LEN = 32


class ProfileKeyError(Exception):
    """The profile key is missing, malformed, or not the key the store was made with."""


class DecryptError(Exception):
    """A stored value failed authentication: wrong key, tampering, or a moved value."""


def generate_key() -> str:
    """A new master key, printed as URL-safe base64 for EDITH_PROFILE_KEY."""
    return base64.urlsafe_b64encode(secrets.token_bytes(KEY_LEN)).decode().rstrip("=")


def decode_key(text: str) -> bytes:
    raw = (text or "").strip()
    if not raw:
        raise ProfileKeyError("EDITH_PROFILE_KEY is not set (make one with: python -m edith.profiles keygen)")
    try:
        key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except (ValueError, TypeError):
        raise ProfileKeyError("EDITH_PROFILE_KEY is not valid base64") from None
    if len(key) != KEY_LEN:
        raise ProfileKeyError(f"EDITH_PROFILE_KEY must decode to {KEY_LEN} bytes, got {len(key)}")
    return key


def _derive(master: bytes, info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=KEY_LEN, salt=None, info=info).derive(master)


class Cipher:
    def __init__(self, master_key: bytes):
        if len(master_key) != KEY_LEN:
            raise ProfileKeyError("master key must be 32 bytes")
        self._aead = AESGCM(_derive(master_key, b"edith-profiles v1 encryption"))
        self._index_key = _derive(master_key, b"edith-profiles v1 blind index")

    def encrypt(self, plaintext: bytes, aad: str) -> bytes:
        nonce = os.urandom(NONCE_LEN)
        return VERSION + nonce + self._aead.encrypt(nonce, plaintext, aad.encode())

    def decrypt(self, blob: bytes, aad: str) -> bytes:
        if not blob or blob[:1] != VERSION or len(blob) < 1 + NONCE_LEN + 16:
            raise DecryptError(f"unreadable value at {aad}")
        nonce, ct = blob[1 : 1 + NONCE_LEN], blob[1 + NONCE_LEN :]
        try:
            return self._aead.decrypt(nonce, ct, aad.encode())
        except InvalidTag:
            raise DecryptError(f"value at {aad} failed authentication") from None

    def index(self, *parts: str) -> bytes:
        """Keyed hash for equality lookups. Same input, same output; useless without the key."""
        msg = "\x00".join(parts).encode()
        return hmac.new(self._index_key, msg, hashlib.sha256).digest()
