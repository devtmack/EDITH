import gzip

import httpx
import pytest

from edith_engine.net import BlockedAddress, PinnedTransport, SafeClient, TooLarge, is_public_ip


def resolver_for(*ips):
    async def resolve(host, port):
        return list(ips)

    return resolve


def test_public_addresses_only():
    assert is_public_ip("1.1.1.1")
    assert is_public_ip("2606:4700:4700::1111")
    for bad in ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1", "0.0.0.0", "224.0.0.1", "not-an-ip"]:
        assert not is_public_ip(bad), bad


async def test_loopback_is_refused_before_any_connection():
    hit = False

    async def handler(request):
        nonlocal hit
        hit = True
        return httpx.Response(200, content=b"secret")

    transport = PinnedTransport(inner=httpx.MockTransport(handler), resolver=resolver_for("127.0.0.1"))
    client = SafeClient(transport=transport)
    with pytest.raises(BlockedAddress):
        await client.get("http://metadata.internal/latest/meta-data/")
    assert hit is False, "must refuse before the connection is made"


async def test_metadata_address_cannot_be_reached_even_by_ip():
    transport = PinnedTransport(
        inner=httpx.MockTransport(lambda r: httpx.Response(200, content=b"creds")),
        resolver=resolver_for("169.254.169.254"),
    )
    with pytest.raises(BlockedAddress):
        await SafeClient(transport=transport).get("http://169.254.169.254/")


async def test_one_bad_answer_poisons_the_whole_name():
    # A rebound name that answers both public and private must be refused.
    transport = PinnedTransport(
        inner=httpx.MockTransport(lambda r: httpx.Response(200)),
        resolver=resolver_for("93.184.216.34", "10.0.0.1"),
    )
    with pytest.raises(BlockedAddress):
        await SafeClient(transport=transport).get("https://example.com/")


async def test_public_url_is_pinned_with_the_original_host_header():
    seen = {}

    async def handler(request):
        seen["url"] = str(request.url)
        seen["host"] = request.headers.get("host")
        seen["sni"] = request.extensions.get("sni_hostname")
        return httpx.Response(200, content=b'{"ok": true}')

    transport = PinnedTransport(inner=httpx.MockTransport(handler), resolver=resolver_for("93.184.216.34"))
    body = await SafeClient(transport=transport).get_json("https://example.com/api/user")
    assert body == {"ok": True}
    assert seen["url"].startswith("https://93.184.216.34/")
    assert seen["host"] == "example.com"
    assert seen["sni"] == "example.com"


async def test_oddports_and_schemes_are_refused():
    with pytest.raises(BlockedAddress):
        await SafeClient(transport=PinnedTransport(resolver=resolver_for("1.1.1.1"))).get("http://example.com:8080/")
    with pytest.raises(BlockedAddress):
        await SafeClient(transport=PinnedTransport(resolver=resolver_for("1.1.1.1"))).get("file:///etc/passwd")


async def test_response_size_is_capped():
    big = b"x" * 2048
    transport = PinnedTransport(
        inner=httpx.MockTransport(lambda r: httpx.Response(200, content=big)),
        resolver=resolver_for("93.184.216.34"),
    )
    with pytest.raises(TooLarge):
        await SafeClient(transport=transport).get("https://example.com/", max_bytes=1024)


async def test_decoded_body_is_returned_without_encoding_headers():
    """aiter_bytes() decodes, so leaving content-encoding on would double-decompress."""
    transport = PinnedTransport(
        inner=httpx.MockTransport(
            lambda r: httpx.Response(
                200, headers={"content-encoding": "gzip"}, content=gzip.compress(b"hello")
            )
        ),
        resolver=resolver_for("93.184.216.34"),
    )
    response = await SafeClient(transport=transport).get("https://example.com/")
    assert "content-encoding" not in response.headers
    assert response.text == "hello"


def test_a_proxy_replaces_the_pinned_transport_and_says_so(caplog):
    import logging

    with caplog.at_level(logging.WARNING, logger="edith.net"):
        client = SafeClient(proxy="http://127.0.0.1:3128")
    assert not isinstance(client._transport, PinnedTransport)
    assert client.proxy == "http://127.0.0.1:3128"
    assert "pinning is disabled" in caplog.text
