"""Data model: people (Ceasar and the Student Assistants), their sign-in sessions, when students are free, and the schedule."""
from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, Date, DateTime, ForeignKey, String, or_
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

TS = DateTime(timezone=True)


def now() -> datetime:
    """The current time in UTC (shown in Central time by the web app)."""
    return datetime.now(timezone.utc)


def today() -> date:
    """Today's date in Texas, where the students work (tests set it)."""
    return now().astimezone(ZoneInfo("America/Chicago")).date()


class User(Base):
    """Ceasar (role "manager") or a Student Assistant (role "sa").

    An SA starts as a row Ceasar adds (invited, no password). Signing up sets the password and signed_up_at."""

    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    email: Mapped[str] = mapped_column(String(200), unique=True)  # always lower-case
    phone: Mapped[str | None] = mapped_column(String(10))  # 10 digits, no +1 (added when texting); None until they sign up
    role: Mapped[str] = mapped_column(String(10))  # "manager" | "sa"
    password_hash: Mapped[str | None] = mapped_column(String(200))  # None = invited, not signed up yet
    signed_up_at: Mapped[datetime | None] = mapped_column(TS)  # signing up = agreeing to texts (said on the page), so also when they agreed
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    removed_on: Mapped[date | None] = mapped_column(Date)  # first day they're gone (Texas date); None = active. Checked on read


def active_on(day: date) -> ColumnElement[bool]:
    """SQL condition: the user isn't removed yet on `day`."""
    return or_(User.removed_on.is_(None), User.removed_on > day)


def removed(u: User) -> bool:
    """True once the user's removal date has come: they can't sign in, sign up or use a session."""
    return u.removed_on is not None and u.removed_on <= today()


class LoginSession(Base):
    """One signed-in browser. Only a hash of the cookie's token is stored, so a leaked table can't be used to sign in."""

    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(TS)


class FreeHours(Base):
    """When a student is free, one row per week: their normal week, or one week that's different (sick, out of town)."""

    __tablename__ = "free_hours"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    week: Mapped[str] = mapped_column(String(10), primary_key=True)  # "normal" or that week's Monday, "2026-12-14"
    slots: Mapped[str] = mapped_column(String(90))  # "1" free, "0" not, "-" same as the normal week; half hours, Mon 8:00 first, 18 a day
    note: Mapped[str | None] = mapped_column(String(60))
    updated_at: Mapped[datetime] = mapped_column(TS, default=now, onupdate=now)


class Schedule(Base):
    """One week of the schedule. A draft until Ceasar publishes it."""

    __tablename__ = "schedules"
    week: Mapped[str] = mapped_column(String(10), primary_key=True)  # that week's Monday, "2026-12-21"; one draft per week
    published_at: Mapped[datetime | None] = mapped_column(TS)  # None = draft; otherwise the latest publish time


class Shift(Base):
    """One person on one half hour. The key on all three columns means nobody is on a slot twice."""

    __tablename__ = "shifts"
    week: Mapped[str] = mapped_column(ForeignKey("schedules.week", ondelete="CASCADE"), primary_key=True)
    slot: Mapped[int] = mapped_column(primary_key=True)  # 0-89, same numbering as free hours
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)


class DraftRules(Base):
    """Ceasar's draft rules, in half-hour slots. At most one row (id 1); none = the defaults in draft.Rules."""

    __tablename__ = "draft_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    need: Mapped[int]
    min_slots: Mapped[int]
    max_slots: Mapped[int]
    gap_slots: Mapped[int]
    cap_slots: Mapped[int]


class Settings(Base):
    """Ceasar's gap settings. At most one row (id 1); none = Manual, no notice, pick-ups on."""

    __tablename__ = "settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    auto_fill: Mapped[bool]  # True = text free students as soon as someone can't make it
    notice_hours: Mapped[int]  # students can't drop a shift inside this many hours of its start; 0 = until it starts
    allow_pickups: Mapped[bool]  # True = students may pick up slots that are short of people (the draft rule)


class Alert(Base):
    """A student can't make a shift they dropped. Stays on Ceasar's list until he dismisses it."""

    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    week: Mapped[str] = mapped_column(String(10))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    first_slot: Mapped[int]
    last_slot: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    dismissed_at: Mapped[datetime | None] = mapped_column(TS)  # None = still on Ceasar's list


class PostedFree(Base):
    """A student's full free time for a week, frozen when Ceasar publishes it, so later free-hour edits only shape later weeks.
    A full copy, never a "different week" row: those only hold differences from the normal week, which can still change."""

    __tablename__ = "posted_free"
    week: Mapped[str] = mapped_column(String(10), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    slots: Mapped[str] = mapped_column(String(90))


class PostedShift(Base):
    """A week's shifts as students last saw them, saved at Unpublish, so the next publish texts only those whose shifts changed.
    Taken at Unpublish, not Publish: pick-ups and drops while published are the students' own doing, not changes to tell them about."""

    __tablename__ = "posted_shifts"
    week: Mapped[str] = mapped_column(String(10), primary_key=True)
    slot: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)


class ResetCode(Base):
    """A 6-digit forgot-password code sent by text. Only its hash is stored, like session tokens.
    Rows are kept after use: they count toward the 3-an-hour limit."""

    __tablename__ = "reset_codes"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(TS)
    tries: Mapped[int] = mapped_column(default=0)  # wrong guesses; dead at RESET_TRIES
    used_at: Mapped[datetime | None] = mapped_column(TS)  # None = still usable; also set when a newer code replaces it
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
