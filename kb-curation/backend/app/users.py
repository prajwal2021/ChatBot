"""Reviewer accounts: password hashing and the command that creates them.

    python -m app.users add "Jane Doe"     # asks for the password; makes an admin; on an existing name, resets it
"""
from __future__ import annotations

import argparse
import getpass
import re
import hashlib
import hmac
import secrets
import sys

from fastapi import Cookie, Depends, HTTPException, Request
from sqlalchemy import delete, func, or_, select, true
from sqlalchemy.orm import Session

from .db import get_db
from .models import LoginSession, SnArticle, SnCategory, User, now
from .servicenow import descendants

MIN_PASSWORD = 8

# What a person is, platform-wide. The KBs they open are still kb_ids / cat_ids.
#   admin     everything, every KB, users, Orbit & Worklog
#   kb_owner  only their knowledge bases (kb_ids), which they run end to end: review, release, publish, the
#             chatbot and support site settings. Personal KB if it is switched on. No Orbit, Worklog, Team KB or users.
#   member    what their switches give: KBs or categories to review (admins release), Personal KB, Orbit & Worklog
ROLES = ("admin", "kb_owner", "member")
# Routes someone with must_change_password may still call: who they are, change it, sign out.
PASSWORD_FIRST = ("/api/me", "/api/me/password", "/api/logout")
# KB Curation content. Someone with kb_view_only may read these but not change them: any other method is refused.
# Signal, Personal KB, Team KB, Orbit and Worklog are other products and are not covered.
KB_PATHS = ("/api/chatbots", "/api/servicenow/", "/api/sources", "/api/entries", "/api/categories")
KB_READS = re.compile(r"^/api/chatbots/[^/]+/try$")      # a POST that only asks the live chatbot a question
KB_WRITES = re.compile(r"^/api/signal/topics/\d+/draft$")  # outside KB_PATHS but writes a KB article (Signal → draft)
SAFE = ("GET", "HEAD", "OPTIONS")
VIEW_ONLY = "Your account can view knowledge bases but not change them."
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


def add_user_columns(con) -> None:
    """Add the role columns to a users table made before roles existed. Safe to run on every start."""
    # DEFAULT true first, so every user from before roles becomes an admin exactly once; new rows then get false
    con.exec_driver_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT true")
    con.exec_driver_sql("ALTER TABLE users ALTER COLUMN is_admin SET DEFAULT false")
    con.exec_driver_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS kb_ids JSONB NOT NULL DEFAULT '[]'::jsonb")
    con.exec_driver_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS cat_ids JSONB NOT NULL DEFAULT '[]'::jsonb")
    con.exec_driver_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS personal_kb BOOLEAN NOT NULL DEFAULT true")
    con.exec_driver_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS pk_can_create BOOLEAN NOT NULL DEFAULT true")
    con.exec_driver_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS team_role VARCHAR(10)")
    con.exec_driver_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS role VARCHAR(12)")
    con.exec_driver_sql("UPDATE users SET role = CASE WHEN is_admin THEN 'admin' ELSE 'member' END WHERE role IS NULL")
    con.exec_driver_sql("ALTER TABLE users ALTER COLUMN role SET DEFAULT 'member'")
    con.exec_driver_sql("ALTER TABLE users ALTER COLUMN role SET NOT NULL")
    con.exec_driver_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS email VARCHAR(200)")
    con.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower ON users (lower(email))")
    con.exec_driver_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS must_change_password BOOLEAN NOT NULL DEFAULT false")
    con.exec_driver_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS kb_view_only BOOLEAN NOT NULL DEFAULT false")
    con.exec_driver_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS agentscope BOOLEAN NOT NULL DEFAULT false")


def token_hash(token: str) -> str:
    """The session token as stored in the database (sha256 hex): the raw token only ever lives in the cookie."""
    return hashlib.sha256(token.encode()).hexdigest()


def find_user(db: Session, name: str) -> User | None:
    """Look up a user by name or email, ignoring case ('jane doe' finds 'Jane Doe')."""
    n = name.strip().lower()
    return db.scalar(select(User).where(or_(func.lower(User.name) == n, func.lower(User.email) == n)).limit(1))


def is_kb_owner(user: User) -> bool:
    return user.role == "kb_owner" and not user.is_admin


def manages(user: User, bot_id: int) -> bool:
    """May run this knowledge base end to end (release, publish, its chatbot and support site): admins, and a KB
    owner for the KBs they own."""
    return bool(user.is_admin or (is_kb_owner(user) and bot_id in (user.kb_ids or [])))


def view_only(user: User) -> bool:
    """Sees their knowledge bases but changes nothing in them (never an admin or KB owner)."""
    return bool(user.kb_view_only and not user.is_admin and not is_kb_owner(user))


def sees_releases(user: User, bot_id: int, cats: set[int] | None = None) -> bool:
    """May look at releases: whoever runs the KB, and a view-only person who has the whole of it."""
    return manages(user, bot_id) or (view_only(user) and bot_id in (user.kb_ids or []))


def can_agentscope(user: User) -> bool:
    return bool(user.is_admin or user.agentscope)


def can_work(user: User) -> bool:
    """May open Orbit & Worklog: admins, and members with Personal KB on. Never a KB owner."""
    return bool(user.is_admin or (user.personal_kb and not is_kb_owner(user)))


def set_role(user: User, role: str) -> None:
    """Make `user` an admin, KB owner or member; is_admin follows. A KB owner has no category grants (they own whole
    KBs) and is not on the dev team."""
    if role not in ROLES:
        raise HTTPException(400, "Unknown role.")
    user.role = role
    user.is_admin = role == "admin"
    if role == "kb_owner":
        user.cat_ids = []
        user.team_role = None
    if role != "member":
        user.kb_view_only = False              # admins and KB owners change what they see


def current_user(request: Request, kb_session: str | None = Cookie(default=None), db: Session = Depends(get_db)) -> User:
    """The signed-in user, from the session cookie. 401 when missing, unknown or expired. Someone whose password an
    admin set gets 403 everywhere but PASSWORD_FIRST until they choose their own."""
    s = db.get(LoginSession, token_hash(kb_session)) if kb_session else None
    if s and s.expires_at < now():
        db.delete(s)
        db.commit()
        s = None
    user = db.get(User, s.user_id) if s else None
    if not user:
        raise HTTPException(401, "Please sign in")
    path = request.url.path
    if user.must_change_password and path not in PASSWORD_FIRST:
        raise HTTPException(403, "Choose a new password first.")
    kb_write = (path.startswith(KB_PATHS) and not KB_READS.match(path)) or KB_WRITES.match(path)
    if request.method not in SAFE and kb_write and view_only(user):
        raise HTTPException(403, VIEW_ONLY)
    return user


def allowed_cats(db: Session, user: User, chatbot_id: int) -> set[int] | None:
    """What of this KB the user may see and change. None: all of it (admins, and KBs in kb_ids). Otherwise the
    ServiceNow category ids they picked in this KB plus every subcategory; an empty set means no access at all."""
    if user.is_admin or chatbot_id in (user.kb_ids or []):
        return None
    picked = db.scalars(select(SnCategory.id).where(SnCategory.chatbot_id == chatbot_id, SnCategory.id.in_(user.cat_ids or []))).all()
    return {d for c in picked for d in descendants(db, c)}


def fits(cats: set[int] | None, *cat_ids: int | None) -> bool:
    """True if any of these category ids is inside `cats` (from allowed_cats). None means the whole KB, so always True."""
    return cats is None or any(c in cats for c in cat_ids)


def article_in(cats: set[int] | None):
    """SQL filter: articles whose category, or proposed category, the user may open."""
    return true() if cats is None else SnArticle.category_id.in_(cats) | SnArticle.p_category_id.in_(cats)


def can_connect(user: User) -> bool:
    """May use the Claude connector: for Orbit (can_work) or for Personal KB."""
    return bool(can_work(user) or user.is_admin or user.personal_kb)


def connect_user(user: User = Depends(current_user)) -> User:
    """The signed-in user, if the Claude connector has anything for them (Orbit, or Personal KB)."""
    if not can_connect(user):
        raise HTTPException(403, "Nothing in KB Curation is turned on for Claude on your account.")
    return user


def work_user(user: User = Depends(current_user)) -> User:
    """The signed-in user, if Orbit & Worklog are open to them (see can_work)."""
    if not can_work(user):
        raise HTTPException(403, "Orbit and Worklog are not turned on for your account.")
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    """The signed-in user, if they are an admin. 403 otherwise."""
    if not user.is_admin:
        raise HTTPException(403, "Admins only")
    return user


def owned(db: Session, model, row_id: int, user: User):
    """The row, or None when it is missing or in a KB the user can't open whole: callers answer both the same way."""
    row = db.get(model, row_id)
    return row if row and allowed_cats(db, user, row.chatbot_id) is None else None


def actor(user: User = Depends(current_user)) -> str:
    """Who did it, for History: the signed-in name (FastAPI runs current_user once per request)."""
    return user.name


def add_user(name: str) -> None:
    """Create the user, or reset the password of an existing one. Prompts for the password twice."""
    from .db import Base, SessionLocal, engine  # only the command needs these

    name = name.strip()
    if not name or len(name) > 80:
        sys.exit("Name must be 1 to 80 characters.")
    pw = getpass.getpass("Password: ")
    if len(pw) < MIN_PASSWORD:
        sys.exit(f"Password must be at least {MIN_PASSWORD} characters.")
    if getpass.getpass("Again:    ") != pw:
        sys.exit("Passwords don't match.")

    Base.metadata.create_all(engine, tables=[User.__table__, LoginSession.__table__])  # works before the API first starts
    with engine.begin() as con:
        add_user_columns(con)
    with SessionLocal() as db:
        user = find_user(db, name)
        if user:
            user.password_hash = hash_password(pw)
            set_role(user, "admin")  # the CLI is the way back in after a lockout
            user.must_change_password = False
            db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))  # signed out everywhere
            msg = f"Password reset for {user.name} (admin)"
        else:
            db.add(User(name=name, password_hash=hash_password(pw), is_admin=True, role="admin"))
            msg = f"Added {name} (admin)"
        db.commit()
    print(msg)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(prog="python -m app.users")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("add", help="add a user or reset their password").add_argument("name")
    add_user(ap.parse_args().name)
