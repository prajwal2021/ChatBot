"""Ceasar's student list: who's on it, adding someone (they show as Invited until they sign up), and removing someone
now or after their last day (hidden, never erased: their past shifts stay in old schedules)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import free, models, schedule, settings, shifts, texts
from .db import get_db
from .draft import PER_DAY
from .models import FreeHours, LoginSession, Schedule, Shift, User
from .users import norm_email, norm_phone, require_manager

router = APIRouter(prefix="/api/students", dependencies=[Depends(require_manager)])


class StudentIn(BaseModel):
    name: str
    email: str
    phone: str | None = None  # Ceasar often only knows name and email; the student gives it at sign-up


def clean_person(name: str | None, email: str | None, phone: str | None) -> tuple[str, str, str | None]:
    """Trimmed name, normalised email and phone (None when left blank). 422 with a message the form can show."""
    name, email = (name or "").strip(), norm_email(email or "")
    if not name or len(name) > 80:
        raise HTTPException(422, "Enter a name (up to 80 characters)")
    if "@" not in email or len(email) > 200:
        raise HTTPException(422, "Enter a valid email")
    if not (phone or "").strip():
        return name, email, None
    try:
        return name, email, norm_phone(phone)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


class StudentPatch(BaseModel):
    """Only the fields sent are changed. A blank phone clears it."""

    name: str | None = None
    email: str | None = None
    phone: str | None = None


def as_json(u: User) -> dict:
    return {"id": u.id, "name": u.name, "email": u.email, "phone": u.phone,
            "status": "signed_up" if u.password_hash else "invited",
            "removed_on": u.removed_on.isoformat() if u.removed_on else None}


def student(db: Session, student_id: int) -> User:
    """The student with that id. 404 for anyone else, so the manager's own account is never touched here."""
    u = db.get(User, student_id)
    if not u or u.role != "sa":
        raise HTTPException(404, "No such student")
    return u


@router.get("")
def list_students(db: Session = Depends(get_db)):
    """Every student, with their normal week, the weeks from this one on that differ from it (with their hours),
    and their hours in next week's schedule (None until that week is opened).
    A posted week's hours are the frozen ones the Schedule page uses, so the two pages never disagree."""
    normals = dict(db.execute(select(FreeHours.user_id, FreeHours.slots).where(FreeHours.week == free.NORMAL)).all())
    busy = "0" * free.SLOTS
    posted = set(free.posted_weeks(db))
    frozen: dict[str, dict[int, str]] = {}  # posted week -> everyone's hours, worked out once per week
    changes = defaultdict(list)  # by student, from one query instead of one per student
    for f in db.scalars(select(FreeHours).where(FreeHours.week != free.NORMAL, FreeHours.week >= free.this_monday().isoformat())
                        .order_by(FreeHours.week)):
        if f.week in posted:
            slots = frozen.setdefault(f.week, schedule.free_for_week(db, f.week))[f.user_id]
        else:
            slots = free.with_normal(f.slots, normals.get(f.user_id, busy))
        changes[f.user_id].append({"week": f.week, "note": f.note, "slots": slots, "posted": f.week in posted})
    nxt = (free.this_monday() + timedelta(days=7)).isoformat()
    slots = dict(db.execute(select(Shift.user_id, func.count()).where(Shift.week == nxt).group_by(Shift.user_id)).all())
    opened = db.get(Schedule, nxt) is not None
    return [as_json(u) | {"normal": normals.get(u.id, busy), "changes": changes[u.id], "hours_next_week": slots.get(u.id, 0) / 2 if opened else None}
            for u in db.scalars(select(User).where(User.role == "sa").order_by(User.name))]


@router.post("")
def add_student(b: StudentIn, db: Session = Depends(get_db)):
    name, email, phone = clean_person(b.name, b.email, b.phone)
    u = User(name=name, email=email, phone=phone, role="sa")
    db.add(u)
    try:
        db.commit()
    except IntegrityError as e:  # the unique email: also catches two adds of the same email at once
        db.rollback()
        raise HTTPException(409, "That email is already on the list") from e
    return as_json(u)


@router.patch("/{student_id}")
def edit_student(student_id: int, b: StudentPatch, db: Session = Depends(get_db)):
    """Ceasar fixes a student's name, email or phone (e.g. a typo that stops them signing up)."""
    u = student(db, student_id)
    sent = b.model_fields_set
    name, email, phone = clean_person(b.name if "name" in sent else u.name, b.email if "email" in sent else u.email,
                                      b.phone if "phone" in sent else u.phone)
    u.name, u.email, u.phone = name, email, phone
    try:
        db.commit()
    except IntegrityError as e:  # the new email belongs to someone else
        db.rollback()
        raise HTTPException(409, "That email is already on the list") from e
    return as_json(u)


# ── removing and restoring ────────────────────────────────────────────────────
class RemoveIn(BaseModel):
    last_day: date | None = None  # None = remove now


def gone_from(last_day: date | None) -> date:
    """The first day the student is gone: today for Remove now, else the day after their last day."""
    if last_day is None:
        return models.today()
    if last_day < models.today():
        raise HTTPException(422, "Pick today or a later day")
    return last_day + timedelta(days=1)


def freed(db: Session, user_id: int, removed_on: date) -> list[tuple[str, int, int]]:
    """Their shifts in this week and next (published or draft), on days from removed_on on, that haven't started:
    (week, first slot, last slot). Started and past shifts stay as history."""
    monday, t = free.this_monday(), shifts.now()
    out = []
    for week in (monday.isoformat(), (monday + timedelta(weeks=1)).isoformat()):
        first = (removed_on - date.fromisoformat(week)).days * PER_DAY  # their first slot gone; negative = the whole week
        mine = db.scalars(select(Shift.slot).where(Shift.week == week, Shift.user_id == user_id, Shift.slot >= first))
        out += [(week, a, b) for a, b in shifts.runs(mine) if shifts.slot_start(week, a) > t]
    return out


@router.get("/{student_id}/frees")
def frees(student_id: int, last_day: date | None = None, db: Session = Depends(get_db)):
    """How many shifts removing them would free, for the Remove box. Same choice as the remove route."""
    return {"shifts": len(freed(db, student(db, student_id).id, gone_from(last_day)))}


@router.post("/{student_id}/remove")
def remove(student_id: int, b: RemoveIn, tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """Take a student off now or after their last day, and free their shifts from then on.
    Gaps in posted weeks are texted out if Ceasar chose Automatic; no alert and no text to him, since he did it."""
    u = student(db, student_id)
    gone = gone_from(b.last_day)
    runs = freed(db, u.id, gone)
    for week, a, z in runs:
        db.execute(delete(Shift).where(Shift.week == week, Shift.user_id == u.id, Shift.slot.between(a, z)))
    u.removed_on = gone
    if gone == models.today():  # signed out everywhere now; a later date is caught on read when it comes
        db.execute(delete(LoginSession).where(LoginSession.user_id == u.id))
    db.commit()  # shifts and the date together
    if settings.current_settings(db).auto_fill:
        for week, a, z in runs:
            s = db.get(Schedule, week)
            if s and s.published_at:  # a draft's gaps are Ceasar's to fill before he publishes
                shifts.text_helpers(tasks, db, week, a, z, exclude=u.id)
    return as_json(u)


@router.post("/{student_id}/restore")
def restore(student_id: int, db: Session = Depends(get_db)):
    """Undo a removal: same account, password, phone and free hours. Shifts freed earlier don't come back."""
    u = student(db, student_id)
    u.removed_on = None
    db.commit()
    return as_json(u)


@router.post("/{student_id}/text-invite")
def text_invite(student_id: int, tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """Text an invited student their sign-up link. Same words as Copy invite on the Students page: keep them in step."""
    u = student(db, student_id)
    if u.password_hash or u.removed_on:
        raise HTTPException(409, "Only invited students can be texted an invite")
    if not u.phone:
        raise HTTPException(409, "Add a phone number first")
    tasks.add_task(texts.send_text, u.phone, f"Hi {u.name.split()[0]}, you've been added to TTU SA Staffing. "
                                             f"Sign up with {u.email} to set the hours you're free: {texts.link('/signup')}")
    return {"ok": True}
