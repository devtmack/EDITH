#!/usr/bin/env python3
"""Probe a candidate registration check and show what it answers.

    python scripts/probe_check.py --url "https://site/api?email={email}"

Runs the URL with a random *unregistered* address and prints the status and body. The
marker that appears here is the check's `absent_if`. The `exists_if` is the opposite answer
the site gives for a registered address — verify that with an address you control before
committing the row.

Uses the engine's own SafeClient, so the SSRF rules and size caps apply.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "src"))

from edith_engine.net import SafeClient  # noqa: E402


def random_address() -> str:
    return f"edith-probe-{secrets.token_hex(6)}@gmail.com"


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="URL; {email} and {email_q} are substituted")
    parser.add_argument("--verb", default="GET")
    parser.add_argument("--json", dest="json_body", help="JSON body with {email}")
    parser.add_argument("--data", dest="form_body", help="form body with {email}")
    parser.add_argument("--email", default=None, help="override the random address")
    args = parser.parse_args()

    email = args.email or random_address()
    url = args.url.replace("{email_q}", email).replace("{email}", email)
    body = None
    payload = None
    if args.json_body:
        payload = json.loads(args.json_body.replace("{email}", email))
    elif args.form_body:
        body = args.form_body.replace("{email}", email)

    client = SafeClient()
    try:
        response = await client.request(args.verb, url, json=payload, data=body)
    except Exception as exc:
        print(f"request failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        await client.aclose()

    print(f"status {response.status_code}")
    print(f"address {email}  (assumed NOT registered)")
    text = response.text
    print(f"body {len(text)} bytes:")
    print(text[:1500])
    print("\nNext: run again with --email <an address you know IS registered on that site>")
    print("and use the string that only the registered answer contains as exists_if.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
