"""SA Staffing API."""
from __future__ import annotations

import logging
import secrets
import threading
import time
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Cookie, Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from .config import WEB_ORIGIN
from .db import Base, engine, get_db
from . import free, schedule, settings, shifts, students, texts
from .models import LoginSession, ResetCode, User, now, removed
from .users import (COOKIE, DUMMY_HASH, MIN_PASSWORD, current_user, hash_password, norm_email, norm_phone, start_session,
                    token_hash, verify_password)


logging.basicConfig(format="%(levelname)s:     %(name)s - %(message)s")
logging.getLogger("app").setLevel(logging.INFO)  # show our own info lines, e.g. a text not sent because there are no Twilio keys


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    yield


app = FastAPI(title="SA Staffing", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[WEB_ORIGIN, "http://localhost:3020", "http://127.0.0.1:3020"],
                   allow_methods=["*"], allow_headers=["*"], allow_credentials=True)

# Every route except health, login and sign-up is on this router, so none can be left open by mistake.
api = APIRouter(dependencies=[Depends(current_user)])


@app.get("/api/health")
def health():
    return {"ok": True}


# ── sign-in ───────────────────────────────────────────────────────────────────
class LoginIn(BaseModel):
    email: str
    password: str


REMOVED = "You've been removed from the team. Ask Ceasar if you think this is a mistake."
LOGIN_TRIES, LOGIN_WINDOW = 8, 600  # wrong passwords allowed per email and per address, in this many seconds (as kb-curation)
_login_fails: dict[str, list[float]] = {}
_login_lock = threading.Lock()


def _login_blocked(keys: list[str]) -> bool:
    cut = time.time() - LOGIN_WINDOW
    with _login_lock:
        for k in list(_login_fails):
            _login_fails[k] = [t for t in _login_fails[k] if t > cut]
            if not _login_fails[k]:
                del _login_fails[k]
        return any(len(_login_fails.get(k, [])) >= LOGIN_TRIES for k in keys)


@app.post("/api/login")
def login(b: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    # behind nginx the last X-Forwarded-For entry is the one nginx added itself: the real caller, not something they typed
    ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "")).split(",")[-1].strip()
    email = norm_email(b.email)
    keys = [f"email:{email}", f"ip:{ip}"]
    if _login_blocked(keys):  # checked before the password, so guessing stops costing CPU too
        raise HTTPException(429, "Too many wrong passwords. Wait 10 minutes and try again.")
    user = db.scalar(select(User).where(User.email == email))
    ok = verify_password(b.password, user.password_hash if user and user.password_hash else DUMMY_HASH)
    if not (user and user.password_hash and ok):
        with _login_lock:
            for k in keys:
                _login_fails.setdefault(k, []).append(time.time())
        raise HTTPException(401, "Wrong email or password")
    with _login_lock:
        _login_fails.pop(keys[0], None)
    if removed(user):  # only after the right password, so a stranger never learns the account exists
        raise HTTPException(403, REMOVED)
    start_session(db, user, response)
    return {"name": user.name, "role": user.role}


# ── sign-up ───────────────────────────────────────────────────────────────────
class SignupIn(BaseModel):
    name: str
    email: str
    phone: str
    password: str


@app.post("/api/signup")
def signup(b: SignupIn, response: Response, db: Session = Depends(get_db)):
    """An invited student creates their account. Only emails Ceasar added, and only once.
    Their phone is saved if Ceasar didn't enter one; if he did, it must match.
    The sign-up page says signing up means agreeing to texts, so signed_up_at is also when they agreed."""
    name, email, phone = students.clean_person(b.name, b.email, b.phone)
    if not phone:
        raise HTTPException(422, "Enter your phone number")
    if len(b.password) < MIN_PASSWORD:
        raise HTTPException(422, f"Password must be at least {MIN_PASSWORD} characters")
    # locks the row, so a second sign-up at the same moment waits here and then sees the account exists
    user = db.scalar(select(User).where(User.email == email, User.role == "sa").with_for_update())
    if not user:  # also a manager's email: sign-up never touches a manager account
        raise HTTPException(403, "Ceasar hasn't added this email yet. Ask him to add you.")
    if removed(user):
        raise HTTPException(403, REMOVED)
    if user.password_hash:
        raise HTTPException(409, "This email already has an account. Sign in instead.")
    if user.phone and user.phone != phone:  # Ceasar entered one: it must be theirs
        raise HTTPException(422, "This phone number doesn't match the one Ceasar has for you. Check it, or ask him to fix it.")
    user.name, user.phone, user.password_hash, user.signed_up_at = name, phone, hash_password(b.password), now()
    start_session(db, user, response)  # commits the account and the session together
    return {"name": user.name, "role": user.role}


# ── forgot password ───────────────────────────────────────────────────────────
RESET_LIFE, RESET_TRIES, RESET_PER_HOUR = timedelta(minutes=10), 5, 3
BAD_CODE = "That code didn't work. Ask for a new one."


class ForgotIn(BaseModel):
    email: str


@app.post("/api/forgot")
def forgot(b: ForgotIn, tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """Text a 6-digit code to the phone on the account. Always the same answer, so it never says whether an email
    has an account; only signed-up, not removed people with a phone get a text, at most 3 an hour (each costs money)."""
    # locked, so two requests at once can't both slip under the hourly limit
    user = db.scalar(select(User).where(User.email == norm_email(b.email)).with_for_update())
    if not (user and user.password_hash and user.phone) or removed(user):
        return {"ok": True}
    t = now()
    recent = db.scalar(select(func.count()).select_from(ResetCode)
                       .where(ResetCode.user_id == user.id, ResetCode.created_at > t - timedelta(hours=1)))
    if recent >= RESET_PER_HOUR:
        return {"ok": True}
    db.execute(update(ResetCode).where(ResetCode.user_id == user.id, ResetCode.used_at.is_(None)).values(used_at=t))  # older codes die
    code = f"{secrets.randbelow(10**6):06d}"
    db.add(ResetCode(user_id=user.id, code_hash=token_hash(code), expires_at=t + RESET_LIFE, created_at=t))
    db.commit()
    tasks.add_task(texts.send_text, user.phone, f"Your SA Staffing code is {code}. It expires in 10 minutes.")
    return {"ok": True}


class ResetIn(BaseModel):
    email: str
    code: str
    password: str


@app.post("/api/reset")
def reset(b: ResetIn, response: Response, db: Session = Depends(get_db)):
    """Set a new password with the texted code. Signs this browser in and every other one out.
    Wrong, used, expired or worn-out codes all get one message; a wrong guess counts against the code."""
    if len(b.password) < MIN_PASSWORD:  # before the code, so a too-short password doesn't use it up
        raise HTTPException(422, f"Password must be at least {MIN_PASSWORD} characters")
    email = norm_email(b.email)
    # locked, so guesses sent at the same moment are counted one after another
    user = db.scalar(select(User).where(User.email == email).with_for_update())
    if not user or removed(user):
        raise HTTPException(400, BAD_CODE)
    rc = db.scalar(select(ResetCode).where(ResetCode.user_id == user.id, ResetCode.used_at.is_(None),
                                           ResetCode.expires_at > now(), ResetCode.tries < RESET_TRIES)
                   .order_by(ResetCode.created_at.desc(), ResetCode.id.desc()).limit(1))
    if not rc:
        raise HTTPException(400, BAD_CODE)
    if not secrets.compare_digest(rc.code_hash, token_hash(b.code.strip())):  # same time however close the guess is
        rc.tries += 1
        db.commit()
        raise HTTPException(400, BAD_CODE)
    rc.used_at = now()
    user.password_hash = hash_password(b.password)
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))  # signed out everywhere
    with _login_lock:
        _login_fails.pop(f"email:{email}", None)  # wrong passwords before the reset no longer block them
    start_session(db, user, response)  # commits the password, the used code and this browser's session together
    return {"name": user.name, "role": user.role}


@api.post("/api/logout")
def logout(response: Response, sa_session: str | None = Cookie(default=None), db: Session = Depends(get_db)):
    if s := db.get(LoginSession, token_hash(sa_session or "")):
        db.delete(s)
        db.commit()
    response.delete_cookie(COOKIE)
    return {"ok": True}


@api.get("/api/me")
def me(user: User = Depends(current_user)):
    return {"id": user.id, "name": user.name, "email": user.email, "role": user.role, "phone": user.phone}


class PasswordIn(BaseModel):
    current: str
    new: str


@api.post("/api/me/password")
def change_password(b: PasswordIn, user: User = Depends(current_user), sa_session: str | None = Cookie(default=None),
                    db: Session = Depends(get_db)):
    """Change your own password. Every other browser signed in as you is signed out; this one stays."""
    if not verify_password(b.current, user.password_hash or ""):
        raise HTTPException(400, "Wrong password")
    if len(b.new) < MIN_PASSWORD:
        raise HTTPException(422, f"Use at least {MIN_PASSWORD} characters")
    user.password_hash = hash_password(b.new)
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id, LoginSession.token_hash != token_hash(sa_session or "")))
    db.commit()
    return {"ok": True}


class PhoneIn(BaseModel):
    phone: str
    password: str


@api.post("/api/me/phone")
def change_phone(b: PhoneIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Change your own phone (Ceasar too). Needs your password: reset codes go to this phone,
    so someone at an unlocked laptop could otherwise point it at theirs and take the account."""
    if not verify_password(b.password, user.password_hash or ""):
        raise HTTPException(400, "Wrong password")
    try:
        user.phone = norm_phone(b.phone)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    db.commit()
    return {"phone": user.phone}


app.include_router(api)
app.include_router(students.router)
app.include_router(free.router)
app.include_router(schedule.router)
app.include_router(settings.router)
app.include_router(shifts.router)
