"""Command line: `python -m edith serve`, `hash-password` or `email-sites EMAIL`."""

from __future__ import annotations

import argparse
import getpass
import sys


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="edith", description="EDITH: Every Digital Identity, Traced Here")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the engine (the JSON API the website calls)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    sub.add_parser("hash-password", help="make a value for EDITH_PASSWORD_HASH")
    c = sub.add_parser(
        "email-sites",
        help="run the email account checks for one address and print every site's answer or failure reason",
    )
    c.add_argument("email")
    args = p.parse_args(argv)

    if args.cmd == "email-sites":
        return _email_sites(args.email)

    if args.cmd == "hash-password":
        from .auth import hash_password

        pw = getpass.getpass("Password: ")
        if len(pw) < 12:
            print("Use at least 12 characters.", file=sys.stderr)
            return 1
        if pw != getpass.getpass("Again: "):
            print("Passwords didn't match.", file=sys.stderr)
            return 1
        print(hash_password(pw))
        return 0

    import uvicorn

    from .config import Settings
    from .web import create_app

    settings = Settings.from_env()
    try:
        app = create_app(settings)
    except RuntimeError as e:
        print(e, file=sys.stderr)
        return 1
    uvicorn.run(app, host=args.host, port=args.port, proxy_headers=True, forwarded_allow_ips="127.0.0.1")
    return 0


def _email_sites(email: str) -> int:
    """Diagnose the email account checks from this machine's IP. Saves nothing."""
    from .config import Settings
    from .modules.email_holehe import REASON_LABEL, check_email, findings_from_results

    outcomes = check_email(email, Settings.from_env())
    for o in outcomes:
        status = {"found": "REGISTERED", "not_found": "not registered"}.get(o.status) or REASON_LABEL[o.status]
        detail = f"  {o.detail}" if o.detail else ""
        print(f"{o.domain:<40} {status:<15} tries={o.attempts}{detail}")
    print(findings_from_results(outcomes).message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
