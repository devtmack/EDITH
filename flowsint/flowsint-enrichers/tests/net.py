"""EDITH patch: skip tests that need public DNS when there is none.

Some upstream tests pass a real hostname through the SSRF guard, which resolves it
before any (mocked) request. In a sandbox without DNS that fails for a reason that
has nothing to do with the code under test, so those tests skip there and run
everywhere else (GitHub's runners resolve names).
"""

import socket

import pytest


def resolves(host: str) -> bool:
    try:
        socket.getaddrinfo(host, 443)
        return True
    except OSError:
        return False


def requires_dns(host: str):
    return pytest.mark.skipif(
        not resolves(host),
        reason=f"needs DNS for {host} (the SSRF guard resolves it); none here",
    )
