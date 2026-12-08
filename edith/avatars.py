"""Profile pictures, fetched by the engine and handed to the website as small JPEGs.

The website only loads images from itself (its CSP says so), so the browser
never contacts the sites being searched. When a case page shows a profile
picture, the engine fetches it. The address comes from a third-party page, so:

- Only http and https on ports 80 and 443, no user:password@ in the address,
  and at most 3 redirects, each checked again.
- Every connection goes to an address checked to be on the public internet: no
  loopback, private, link-local (cloud metadata), multicast or reserved ranges.
  The check is made on the address actually connected to, so a DNS answer
  can't change between the check and the connection. (With EDITH_PROXY set,
  the proxy connects; the name is then checked before the request only.)
- At most 5 MB is read in at most 20 seconds. The picture is decoded with
  Pillow (JPEG, PNG, GIF, WebP, BMP or ICO only, at most 40 megapixels) and
  re-encoded as a JPEG of at most 256 px, so only pixels reach the browser.
- Pictures are kept in memory (the latest 300), never written to disk.
"""

from __future__ import annotations

import io
import ipaddress
import socket
import threading
import time
from collections import OrderedDict
from typing import Callable
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx
from PIL import Image

MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 40_000_000
SIZE = 256
MAX_REDIRECTS = 3
TIMEOUT = 10.0
DEADLINE = 20.0
CACHE_SIZE = 300
FAIL_TTL = 600.0
FORMATS = ("JPEG", "PNG", "GIF", "WEBP", "BMP", "ICO")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
BACKGROUND = (37, 42, 49)  # the case page's card color, behind transparent pictures


class AvatarError(Exception):
    pass


def public_ip(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def resolve_public(host: str, port: int) -> list[str]:
    """The host's addresses, or AvatarError unless every one of them is public."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as e:
        raise AvatarError(f"can't resolve {host}") from e
    addrs = list(dict.fromkeys(str(i[4][0]) for i in infos))
    if not addrs or not all(public_ip(a) for a in addrs):
        raise AvatarError(f"{host} isn't on the public internet")
    return addrs


class GuardedBackend(httpcore.SyncBackend):
    """Connects only to public addresses, and to the very address it checked."""

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        addrs = resolve_public(host, port)
        for i, addr in enumerate(addrs):  # in the system's preferred order, e.g. IPv6 then IPv4
            try:
                return super().connect_tcp(addr, port, timeout=timeout, local_address=local_address,
                                           socket_options=socket_options)
            except httpcore.ConnectError:
                if i == len(addrs) - 1:
                    raise


def check_url(url: str) -> tuple[str, int]:
    try:
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as e:
        raise AvatarError("bad address") from e
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise AvatarError("not a web address")
    if port not in (80, 443) or parts.username or parts.password:
        raise AvatarError("unusual address")
    return parts.hostname, port


def _read(chunks, deadline: float) -> bytes:
    buf = bytearray()
    for chunk in chunks:
        buf += chunk
        if len(buf) > MAX_BYTES:
            raise AvatarError("picture too large")
        if time.monotonic() > deadline:
            raise AvatarError("picture took too long")
    return bytes(buf)


def fetch_bytes(url: str, proxy: str | None = None) -> bytes:
    deadline = time.monotonic() + DEADLINE
    headers = {"User-Agent": UA, "Accept": "image/avif,image/webp,image/png,image/*;q=0.8"}
    timeouts = {"connect": TIMEOUT, "read": TIMEOUT, "write": TIMEOUT, "pool": TIMEOUT}
    for _ in range(MAX_REDIRECTS + 1):
        host, port = check_url(url)
        if proxy:
            resolve_public(host, port)
            with httpx.Client(proxy=proxy, timeout=TIMEOUT, follow_redirects=False, trust_env=False) as c:
                with c.stream("GET", url, headers=headers) as r:
                    status, location = r.status_code, r.headers.get("location")
                    body = _read(r.iter_bytes(), deadline) if status == 200 else b""
        else:
            with httpcore.ConnectionPool(ssl_context=httpx.create_ssl_context(), network_backend=GuardedBackend(),
                                         retries=0) as pool:
                try:
                    with pool.stream("GET", url, headers=headers, extensions={"timeout": timeouts}) as r:
                        status = r.status
                        location = next((v.decode("latin-1") for k, v in r.headers if k.lower() == b"location"), None)
                        body = _read(r.iter_stream(), deadline) if status == 200 else b""
                except httpcore.TimeoutException as e:
                    raise AvatarError("picture took too long") from e
                except httpcore.NetworkError as e:
                    raise AvatarError("couldn't connect") from e
                except httpcore.ProtocolError as e:
                    raise AvatarError("bad answer") from e
        if status in (301, 302, 303, 307, 308) and location:
            url = urljoin(url, location)
            continue
        if status != 200:
            raise AvatarError(f"HTTP {status}")
        return body
    raise AvatarError("too many redirects")


def to_jpeg(data: bytes) -> bytes:
    try:
        img = Image.open(io.BytesIO(data), formats=FORMATS)
        if img.width * img.height > MAX_PIXELS:
            raise AvatarError("picture too large")
        img.draft("RGB", (SIZE * 2, SIZE * 2))
        img.load()
    except AvatarError:
        raise
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError, EOFError) as e:
        raise AvatarError("not a picture") from e
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        img = Image.new("RGB", rgba.size, BACKGROUND)
        img.paste(rgba, mask=rgba.getchannel("A"))
    img = img.convert("RGB")
    img.thumbnail((SIZE, SIZE), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85)
    return out.getvalue()


class AvatarCache:
    """Fetches, shrinks and remembers pictures. `fetch` is swapped out in tests."""

    def __init__(self, proxy: str | None = None, fetch: Callable[[str], bytes] | None = None):
        self._fetch = fetch or (lambda url: fetch_bytes(url, proxy))
        self._ok: OrderedDict[str, bytes] = OrderedDict()
        self._failed: dict[str, float] = {}
        self._lock = threading.Lock()

    def get(self, url: str) -> bytes:
        with self._lock:
            if url in self._ok:
                self._ok.move_to_end(url)
                return self._ok[url]
            if time.monotonic() - self._failed.get(url, -FAIL_TTL) < FAIL_TTL:
                raise AvatarError("failed recently")
        try:
            jpeg = to_jpeg(self._fetch(url))
        except AvatarError:
            with self._lock:
                self._failed[url] = time.monotonic()
            raise
        except (httpx.HTTPError, OSError) as e:
            with self._lock:
                self._failed[url] = time.monotonic()
            raise AvatarError("couldn't fetch") from e
        with self._lock:
            self._ok[url] = jpeg
            while len(self._ok) > CACHE_SIZE:
                self._ok.popitem(last=False)
            if len(self._failed) > 4 * CACHE_SIZE:
                self._failed.clear()
        return jpeg
