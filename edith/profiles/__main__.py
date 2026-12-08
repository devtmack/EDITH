"""`python -m edith.profiles keygen` makes a key; `rotate` re-encrypts under a new one."""

from __future__ import annotations

import argparse
import sys

from .config import ProfileSettings
from .crypto import ProfileKeyError, decode_key, generate_key


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="edith.profiles", description="EDITH saved-profile store")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("keygen", help="print a new EDITH_PROFILE_KEY")
    sub.add_parser("check", help="open the store with the current key and count profiles")
    r = sub.add_parser("rotate", help="re-encrypt the store under a new key read from stdin")
    r.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    args = p.parse_args(argv)

    if args.cmd == "keygen":
        print(generate_key())
        return 0

    from . import open_store

    try:
        settings = ProfileSettings.from_env()
        store = open_store(settings)
    except ProfileKeyError as e:
        print(e, file=sys.stderr)
        return 1

    if args.cmd == "check":
        print(f"OK: {len(store.list_profiles())} profiles in {settings.db_path}")
        return 0

    # rotate: the new key comes on stdin so it never lands in shell history
    print("Paste the new key (from keygen) and press Enter:", file=sys.stderr)
    try:
        new = decode_key(sys.stdin.readline())
    except ProfileKeyError as e:
        print(e, file=sys.stderr)
        return 1
    if not args.yes and input("Re-encrypt every profile now? Type yes: ").strip() != "yes":
        return 1
    store.rotate_key(new)
    print("Done. Put the new key in EDITH_PROFILE_KEY now; the old one no longer opens the store.",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
