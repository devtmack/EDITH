"""The HTTP client every source shares.

Sources fetch URLs that a third party controls: an avatar URL on a profile, a
"website" field in a bio, a link in a repo. That is an SSRF surface. A naive
client lets someone point EDITH at `http://169.254.169.254/latest/meta-data/`
or at the Docker gateway and read the server's own cloud credentials.

So this client never lets the OS pick the address at connect time. It resolves
the name itself, rejects the request unless *every* answer is a public unicast
address, then connects to a pinned IP while keeping the original Host header
and TLS SNI. Checking at resolution and connecting to a different address is
what closes the DNS-rebinding hole: a name that flips to 127.0.0.1 between
lookup and connect cannot, because there is no second lookup.

Responses are capped and streamed, so a 40 GB "avatar" cannot exhaust memory.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from collections.abc import Awaitable, Callable, Iterable

import httpx

USER_AGENT = "EDITH/0.1 (+osint engine; contact: owner)"

DEFAULT_TIMEOUT = httpx.Timeout(15.0, connect=8.0)
MAX_BYTES = 5 * 1024 * 1024
ALLOWED_PORTS = frozenset({80, 443})

Resolver = Callable[[str, int], Awaitable[Iterable[str]]]


class BlockedAddress(Exception):
    """The request would have reached somewhere it must not."""


class TooLarge(Exception):
    """The response exceeded the byte cap."""


def is_public_ip(ip: str) -> bool:
    """True only for globally routable unicast addresses."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    # is_global already excludes private, loopback, link-local, reserved,
    # multicast and unspecified space in both v4 and v6.
    return addr.is_global and not addr.is_multicast


async def _system_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    out: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and sockaddr[0] not in out:
            out.append(sockaddr[0])
    return out


class PinnedTransport(httpx.AsyncBaseTransport):
    """An httpx transport that validates DNS answers and pins the connection."""

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver | None = None,
        allowed_ports: frozenset[int] = ALLOWED_PORTS,
    ) -> None:
        self._inner = inner or httpx.AsyncHTTPTransport(retries=1)
        self._resolver = resolver or _system_resolver
        self._allowed_ports = allowed_ports

    async def _pick(self, host: str, port: int) -> str:
        if port not in self._allowed_ports:
            raise BlockedAddress(f"port {port} is not allowed")
        if host.startswith("[") and host.endswith("]"):
            host = host[1:-1]
        try:
            addrs = list(await self._resolver(host, port))
        except (socket.gaierror, OSError) as e:
            raise BlockedAddress(f"cannot resolve {host}: {e}") from None
        if not addrs:
            raise BlockedAddress(f"{host} did not resolve")
        for ip in addrs:
            if not is_public_ip(ip):
                raise BlockedAddress(f"{host} resolves to non-public {ip}")
        return addrs[0]

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        # A redirected or streamed request has no `.content` until it is read, and the
        # pinned copy below needs the bytes.
        await request.aread()
        url = request.url
        if url.scheme not in ("http", "https"):
            raise BlockedAddress(f"scheme {url.scheme!r} is not allowed")
        port = url.port or (443 if url.scheme == "https" else 80)
        host = url.host
        ip = await self._pick(host, port)

        # Connect to the validated IP, but present the real name to the server.
        headers = httpx.Headers(request.headers)
        headers["host"] = host if port == (443 if url.scheme == "https" else 80) else f"{host}:{port}"
        pinned = httpx.Request(
            method=request.method,
            url=url.copy_with(host=ip),
            headers=headers,
            content=request.content,
            extensions={**request.extensions, "sni_hostname": host},
        )
        return await self._inner.handle_async_request(pinned)

    async def aclose(self) -> None:
        await self._inner.aclose()


class SafeClient:
    """Fetch public URLs, capped, with redirects re-validated at every hop.

    One client per instance, lazily created: a throwaway client around a shared
    transport closes that transport when it exits, which breaks every concurrent
    caller. Instances are therefore per-event-loop — the runner makes one per run.
    """

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: httpx.Timeout | None = None,
        proxy: str | None = None,
    ) -> None:
        if transport is not None:
            self._transport = transport
        elif proxy:
            # A proxy resolves and connects on our behalf, so the pinning guarantee no
            # longer applies: the proxy decides egress. Say so rather than pretend.
            logging.getLogger("edith.net").warning(
                "EDITH_PROXY is set: requests go through %s and the SSRF address pinning is "
                "disabled. Use a proxy whose egress you control.",
                proxy,
            )
            self._transport = httpx.AsyncHTTPTransport(proxy=proxy, retries=1)
        else:
            self._transport = PinnedTransport()
        self.proxy = proxy
        self._timeout = timeout or DEFAULT_TIMEOUT
        self._client: httpx.AsyncClient | None = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                transport=self._transport,
                timeout=self._timeout,
                follow_redirects=True,
                max_redirects=5,
                headers={"user-agent": USER_AGENT, "accept": "*/*"},
            )
        return self._client

    async def __aenter__(self) -> "SafeClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
        else:
            await self._transport.aclose()

    async def get(self, url: str, *, max_bytes: int = MAX_BYTES, headers: dict[str, str] | None = None) -> httpx.Response:
        return await self.request("GET", url, max_bytes=max_bytes, headers=headers)

    async def request(
        self,
        method: str,
        url: str,
        *,
        max_bytes: int = MAX_BYTES,
        headers: dict[str, str] | None = None,
        json: object | None = None,
        data: object | None = None,
    ) -> httpx.Response:
        async with self._http().stream(method, url, headers=headers, json=json, data=data) as response:
            chunks: list[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise TooLarge(f"{url} exceeded {max_bytes} bytes")
                chunks.append(chunk)
            # aiter_bytes() hands back *decoded* content, so the encoding
            # headers must go: keeping them makes .text decompress twice.
            result_headers = httpx.Headers(response.headers)
            result_headers.pop("content-encoding", None)
            result_headers.pop("content-length", None)
            return httpx.Response(
                status_code=response.status_code,
                headers=result_headers,
                content=b"".join(chunks),
                request=response.request,
            )

    async def get_text(self, url: str, **kw: object) -> str:
        response = await self.get(url, **kw)  # type: ignore[arg-type]
        return response.text

    async def get_json(self, url: str, **kw: object) -> object:
        response = await self.get(url, **kw)  # type: ignore[arg-type]
        return response.json()
