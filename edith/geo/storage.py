"""Uploaded photos live next to the database: <db dir>/uploads/<sha256>.<ext> plus a .json sidecar.

The case query for a photo is its SHA-256, so the same file uploaded twice is
stored once.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from .metadata import open_oriented  # noqa: F401  (registers HEIF support if installed)

SHA_RE = re.compile(r"^[0-9a-f]{64}$")
FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "TIFF": "tif", "HEIF": "heic", "MPO": "jpg", "GIF": "gif"}
MAX_PIXELS = 120_000_000


class UploadError(ValueError):
    pass


def upload_dir(db_path: str) -> Path:
    return Path(db_path).resolve().parent / "uploads"


def validate(data: bytes, max_mb: int) -> str:
    """Check it's an image we can read. Returns the file extension to store it under."""
    if not data:
        raise UploadError("The file is empty.")
    if len(data) > max_mb * 1024 * 1024:
        raise UploadError(f"The file is over {max_mb} MB.")
    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = img.format or ""
            if img.width * img.height > MAX_PIXELS:
                raise UploadError("The image is too large to process.")
            img.verify()
    except UploadError:
        raise
    except Exception:
        raise UploadError("That file isn't an image EDITH can read (JPEG, PNG, WebP, TIFF, HEIC).")
    ext = FORMATS.get(fmt)
    if not ext:
        raise UploadError(f"Unsupported image format {fmt or 'unknown'}.")
    return ext


def save(db_path: str, data: bytes, filename: str, note: str, max_mb: int) -> str:
    ext = validate(data, max_mb)
    sha = hashlib.sha256(data).hexdigest()
    d = upload_dir(db_path)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{sha}.{ext}"
    if not path.exists():
        path.write_bytes(data)
    side = d / f"{sha}.json"
    meta = {"filename": Path(filename or "").name[:200], "note": (note or "")[:2000], "ext": ext,
            "uploaded": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")}
    side.write_text(json.dumps(meta), encoding="utf-8")
    return sha


def sidecar(db_path: str, sha: str) -> dict:
    if not SHA_RE.match(sha or ""):
        return {}
    p = upload_dir(db_path) / f"{sha}.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def path_for(db_path: str, sha: str) -> Path | None:
    if not SHA_RE.match(sha or ""):
        return None
    ext = sidecar(db_path, sha).get("ext")
    candidates = [upload_dir(db_path) / f"{sha}.{ext}"] if ext in FORMATS.values() else []
    candidates += sorted(upload_dir(db_path).glob(f"{sha}.*"))
    for p in candidates:
        if p.suffix != ".json" and p.is_file():
            return p
    return None


def load(db_path: str, sha: str) -> tuple[bytes, dict]:
    p = path_for(db_path, sha)
    if p is None:
        raise UploadError("The uploaded photo for this case is missing.")
    return p.read_bytes(), sidecar(db_path, sha)


def delete(db_path: str, sha: str) -> None:
    if not SHA_RE.match(sha or ""):
        return
    for p in upload_dir(db_path).glob(f"{sha}.*"):
        p.unlink(missing_ok=True)
