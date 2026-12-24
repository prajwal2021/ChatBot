"""Accounts: password hashing, email/phone cleanup, the signed-in user, and the command that creates Ceasar.

    python -m app.users add-manager "Ceasar Name" ceasar@ttu.edu "806 555 0100"   # asks for the password; resets it if the email exists
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import re
import secrets
import sys
from datetime import timedelta

from fastapi import Cookie, Depends, HTTPException, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import WEB_ORIGIN
from .db import get_db
from .models import LoginSession, User, now, removed

MIN_PASSWORD = 10
COOKIE = "sa_session"
SESSION_LIFE = timedelta(days=30)
# scrypt cost: ~50 ms per hash, slow enough to make guessing billions of passwords impractical
N, R, P = 2**14, 8, 1


def hash_password(pw: str) -> str:
    """Return a one-way, salted hash in the form 'scrypt$<salt hex>$<hash hex>'."""
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=N, r=R, p=P)
    return f"scrypt${salt.hex()}${h.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    """True if `pw` produces `stored`. A malformed stored value is a mismatch, not an error."""
    try:
        algo, salt_hex, hash_hex = stored.split("$")
        if algo != "scrypt":
            return False
        h = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt_hex), n=N, r=R, p=P)
    except ValueError:
        return False
    return hmac.compare_digest(h, bytes.fromhex(hash_hex))  # same time whether close or not


# checked when the email is unknown, so a wrong email takes as long as a wrong password and doesn't reveal who has an account
DUMMY_HASH = hash_password(secrets.token_hex(8))


def norm_email(s: str) -> str:
    """Emails are compared and stored trimmed and lower-case."""
    return s.strip().lower()


def norm_phone(s: str) -> str:
    """A 10-digit US number, ignoring spaces, dashes, dots and brackets. ValueError otherwise."""
    digits = re.sub(r"[\s\-.()]", "", s)
    if not re.fullmatch(r"[0-9]{10}", digits):
        raise ValueError("Enter a 10-digit phone number, like 806 555 0101")
    return digits


def token_hash(token: str) -> str:
    """The session token as stored in the database (sha256 hex): the raw token only ever lives in the cookie."""
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(db: Session, user: User, response: Response) -> None:
    """Sign this browser in as `user`: store the token's hash, put the token in an HttpOnly cookie."""
    token = secrets.token_urlsafe(32)
    db.add(LoginSession(token_hash=token_hash(token), user_id=user.id, expires_at=now() + SESSION_LIFE))
    db.commit()
    response.set_cookie(COOKIE, token, max_age=int(SESSION_LIFE.total_seconds()), httponly=True, samesite="lax",
                        secure=WEB_ORIGIN.startswith("https"))


def current_user(sa_session: str | None = Cookie(default=None), db: Session = Depends(get_db)) -> User:
    """The signed-in user, from the session cookie. 401 when missing, unknown, expired, not signed up or removed."""
    s = db.get(LoginSession, token_hash(sa_session)) if sa_session else None
    if s and s.expires_at < now():
        db.delete(s)
        db.commit()
        s = None
    user = db.get(User, s.user_id) if s else None
    if not user or not user.password_hash or removed(user):
        raise HTTPException(401, "Please sign in")
    return user


def require_manager(user: User = Depends(current_user)) -> User:
    """The signed-in user, if they are the manager. 403 otherwise."""
    if user.role != "manager":
        raise HTTPException(403, "Only the manager can do this")
    return user


def add_manager(name: str, email: str, phone: str) -> None:
    """Create the manager account, or reset its password if the email exists. Prompts for the password twice."""
    from .db import Base, SessionLocal, engine  # only the command needs these

    name, email = name.strip(), norm_email(email)
    if not name or len(name) > 80 or "@" not in email:
        sys.exit("Give a name (1 to 80 characters) and an email.")
    try:
        phone = norm_phone(phone)
    except ValueError as e:
        sys.exit(str(e))
    pw = getpass.getpass("Password: ")
    if len(pw) < MIN_PASSWORD:
        sys.exit(f"Password must be at least {MIN_PASSWORD} characters.")
    if getpass.getpass("Again:    ") != pw:
        sys.exit("Passwords don't match.")

    Base.metadata.create_all(engine)  # works before the API first starts
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if user:
            user.password_hash, user.role = hash_password(pw), "manager"  # the CLI is the way back in after a lockout
            db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))  # signed out everywhere
            msg = f"Password reset for {user.name} (manager)"
        else:
            db.add(User(name=name, email=email, phone=phone, role="manager", password_hash=hash_password(pw)))
            msg = f"Added {name} (manager)"
        db.commit()
    print(msg)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(prog="python -m app.users")
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("add-manager", help="add the manager or reset their password")
    m.add_argument("name")
    m.add_argument("email")
    m.add_argument("phone")
    a = ap.parse_args()
    add_manager(a.name, a.email, a.phone)
