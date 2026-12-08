"""Make or reset the owner's EDITH login (run on the server, inside the API container).

    docker compose exec api python -m app.edith_owner you@example.com

Sign-up through the site is closed (see flowsint-api/app/edith_guard.py), so this
is the only way to make the account. EDITH has one owner: if a different account
already exists, this stops unless you pass --replace, which removes the others'
logins (their investigations stay in the database). Change AUTH_SECRET and
restart to end sessions already signed in.
"""

from __future__ import annotations

import argparse
import getpass
import secrets
import sys

MIN_PASSWORD = 12


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m app.edith_owner", description=__doc__.split("\n\n")[0]
    )
    p.add_argument("email", help="the email you sign in with")
    p.add_argument("--replace", action="store_true", help="remove every other login")
    a = p.parse_args(argv)

    from flowsint_core.core.auth import get_password_hash
    from flowsint_core.core.models import Profile
    from flowsint_core.core.postgre_db import SessionLocal

    email = a.email.strip().lower()
    if "@" not in email:
        print("Use an email address: the sign-in form asks for one.", file=sys.stderr)
        return 2
    pw = getpass.getpass("New password: ")
    if len(pw) < MIN_PASSWORD:
        print(f"Use at least {MIN_PASSWORD} characters.", file=sys.stderr)
        return 2
    if getpass.getpass("Again: ") != pw:
        print("The two passwords differ.", file=sys.stderr)
        return 2

    db = SessionLocal()
    try:
        others = db.query(Profile).filter(Profile.email != email).all()
        if others and not a.replace:
            print(
                f"{len(others)} other login(s) exist. Pass --replace to remove them.",
                file=sys.stderr,
            )
            return 1
        for o in others:
            o.is_active = False
            o.hashed_password = get_password_hash(
                secrets.token_urlsafe(48)
            )  # nobody knows it
        user = db.query(Profile).filter(Profile.email == email).first()
        if user is None:
            user = Profile(email=email, hashed_password=get_password_hash(pw))
            db.add(user)
            verb = "Made"
        else:
            user.hashed_password = get_password_hash(pw)
            user.is_active = True
            verb = "Reset"
        db.commit()
    finally:
        db.close()
    print(f"{verb} the owner login for {email}.")
    if others:
        print(
            "Removed the other logins. To end their open sessions now, change AUTH_SECRET and restart."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
