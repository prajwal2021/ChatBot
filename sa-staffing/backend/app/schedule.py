"""Ceasar's Schedule: the app drafts a week from everyone's free hours, he edits it slot by slot and publishes it.

The draft rules limit only the draft. His own adds and removes are never checked against them."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import free, models, texts
from .db import get_db
from .draft import PER_DAY, Rules, draft
from .models import Alert, DraftRules, FreeHours, PostedFree, PostedShift, Schedule, Shift, User, active_on, now
from .users import require_manager

SLOTS = free.SLOTS
router = APIRouter(prefix="/api/schedule", dependencies=[Depends(require_manager)])


# ── draft rules ────────────────────────────────────────────────────────────────
class RulesIn(BaseModel):
    need: int
    min_slots: int
    max_slots: int
    gap_slots: int
    cap_slots: int


def current_rules(db: Session) -> Rules:
    """Ceasar's saved rules, or the defaults if he never changed them."""
    r = db.get(DraftRules, 1)
    return Rules(r.need, r.min_slots, r.max_slots, r.gap_slots, r.cap_slots) if r else Rules()


# Declared before /{week}, or "rules" would be read as a week.
@router.get("/rules")
def get_rules(db: Session = Depends(get_db)):
    return asdict(current_rules(db))


@router.put("/rules")
def save_rules(b: RulesIn, db: Session = Depends(get_db)):
    """Applies to new drafts and Redraft only; schedules already made stay as they are."""
    ok = (1 <= b.need <= 30 and 1 <= b.min_slots <= b.max_slots <= PER_DAY  # a shift fits in one day
          and 1 <= b.gap_slots <= 16 and b.min_slots <= b.cap_slots <= 58)  # cap fits one shortest shift; 58 slots = 29 h, TTU's limit on breaks
    if not ok:
        raise HTTPException(422, "Check the draft rules")
    r = db.get(DraftRules, 1)
    if not r:
        r = DraftRules(id=1)
        db.add(r)
    for k, v in b.model_dump().items():
        setattr(r, k, v)
    db.commit()
    return b.model_dump()


# ── alerts ─────────────────────────────────────────────────────────────────────
@router.delete("/alerts/{alert_id}")  # before /{week} routes, like /rules
def dismiss_alert(alert_id: int, db: Session = Depends(get_db)):
    """Ceasar has seen it: off his list. Kept in the table."""
    a = db.get(Alert, alert_id)
    if not a:
        raise HTTPException(404, "No such alert")
    a.dismissed_at = now()
    db.commit()
    return {"ok": True}


# ── weeks ──────────────────────────────────────────────────────────────────────
def check_week(week: str) -> tuple[str, bool]:
    """The week as "2026-12-21" and whether it can be changed (this week or next). 422 for a non-Monday or further ahead."""
    try:
        d = date.fromisoformat(week)
    except ValueError as e:
        raise HTTPException(422, "Pick a Monday") from e
    if d.weekday() != 0:
        raise HTTPException(422, "Pick a Monday")
    monday = free.this_monday()
    if d > monday + timedelta(weeks=1):
        raise HTTPException(422, "Pick this week or next")
    return d.isoformat(), d >= monday


def free_for_week(db: Session, week: str) -> dict[int, str]:
    """Every student's free slots that week. A published week answers from its snapshot (no row = never free),
    unless it has none at all: published before snapshots existed.
    Cut off from the day a student is removed, so someone leaving after Friday is drafted and offered spots until then only."""
    s = db.get(Schedule, week)
    snap = {p.user_id: p.slots for p in db.scalars(select(PostedFree).where(PostedFree.week == week))}
    if s and s.published_at and snap:
        out = {uid: snap.get(uid, "0" * SLOTS) for uid in db.scalars(select(User.id).where(User.role == "sa"))}
    else:
        out = live_free(db, week)
    gone = dict(db.execute(select(User.id, User.removed_on).where(User.role == "sa", User.removed_on.is_not(None))).all())
    return {uid: cut(slots, week, gone.get(uid)) for uid, slots in out.items()}


def cut(slots: str, week: str, removed_on: date | None) -> str:
    """The week's free slots with every day from removed_on on marked not free."""
    if removed_on is None:
        return slots
    keep = max(0, min(5, (removed_on - date.fromisoformat(week)).days)) * PER_DAY  # days of this week they're still here
    return slots[:keep] + "0" * (SLOTS - keep)


def live_free(db: Session, week: str) -> dict[int, str]:
    """Every student's free slots that week from their free hours now: the normal week, with that week's differences on top."""
    normal: dict[int, str] = {}
    different: dict[int, str] = {}
    for f in db.scalars(select(FreeHours).where(FreeHours.week.in_([free.NORMAL, week]))):
        (normal if f.week == free.NORMAL else different)[f.user_id] = f.slots
    out = {}
    for uid in db.scalars(select(User.id).where(User.role == "sa")):
        n = normal.get(uid, "0" * SLOTS)
        out[uid] = free.with_normal(different[uid], n) if uid in different else n
    return out


def stretch_at(slots: list[list[int]], need: int, slot: int) -> tuple[int, int] | None:
    """The back-to-back short slots around `slot` on its day, or None if `slot` has enough people."""
    if len(slots[slot]) >= need:
        return None
    day = slot // PER_DAY * PER_DAY
    a = b = slot
    while a > day and len(slots[a - 1]) < need:
        a -= 1
    while b < day + PER_DAY - 1 and len(slots[b + 1]) < need:
        b += 1
    return a, b


def texters(db: Session) -> list[User]:
    """Students who signed up (agreed to texts), gave a phone and aren't removed."""
    return list(db.scalars(select(User).where(User.role == "sa", User.phone.is_not(None), User.password_hash.is_not(None),
                                              active_on(models.today()))))


def to_text(db: Session, week: str) -> tuple[list[User], bool]:
    """Who publishing the week would text, and whether it's a re-publish.
    First publish: every texter. Re-publish: only texters whose shifts differ from what they saw before Unpublish.
    "Published before" = its free time was frozen (kept through Unpublish); the saved shifts may be empty, so they can't tell."""
    people = texters(db)
    if db.scalar(select(PostedFree.week).where(PostedFree.week == week).limit(1)) is None:
        return people, False

    def slots_by_user(model) -> defaultdict[int, set[int]]:
        out: defaultdict[int, set[int]] = defaultdict(set)
        for uid, slot in db.execute(select(model.user_id, model.slot).where(model.week == week)):
            out[uid].add(slot)
        return out

    now_on, saw = slots_by_user(Shift), slots_by_user(PostedShift)
    return [u for u in people if now_on[u.id] != saw[u.id]], True


def add_draft(db: Session, week: str) -> None:
    """Adds a fresh draft's shifts for the week to the session (the caller commits)."""
    names = {u.id: u.name for u in db.scalars(select(User).where(User.role == "sa"))}
    pairs = draft(free_for_week(db, week), names, current_rules(db))
    db.add_all(Shift(week=week, slot=s, user_id=u) for s, u in pairs)


def week_view(db: Session, week: str, editable: bool) -> dict:
    """Everything the Schedule page needs for one week, so the grid and side panel need no other calls."""
    s = db.get(Schedule, week)
    slots: list[list[int]] = [[] for _ in range(SLOTS)]
    for sh in db.scalars(select(Shift).where(Shift.week == week).order_by(Shift.slot, Shift.user_id)):
        slots[sh.slot].append(sh.user_id)
    on = Counter(uid for people in slots for uid in people)
    fr = free_for_week(db, week)
    who, again = to_text(db, week)
    students = [{"id": u.id, "name": u.name, "free": fr[u.id], "hours": on[u.id] / 2}
                # anyone here on any day of the week, so old schedules keep the names of students who left since
                for u in db.scalars(select(User).where(User.role == "sa", active_on(date.fromisoformat(week)))
                                    .order_by(User.name, User.id))]
    return {"week": week, "editable": editable, "exists": s is not None,
            # always UTC: read back from Postgres it comes in the server's time zone, so the same moment would print differently
            "published_at": s.published_at.astimezone(timezone.utc).isoformat() if s and s.published_at else None,
            "slots": slots, "students": students, "rules": asdict(current_rules(db)),
            "alerts": [{"id": a.id, "name": name, "first": a.first_slot, "last": a.last_slot,
                        "created_at": a.created_at.astimezone(timezone.utc).isoformat()}
                       for a, name in db.execute(select(Alert, User.name).join(User, User.id == Alert.user_id)
                                                 .where(Alert.week == week, Alert.dismissed_at.is_(None))
                                                 .order_by(Alert.created_at.desc(), Alert.id.desc()))],
            "texts_on_publish": len(who), "republish": again}


def open_week(db: Session, week: str, unpublished: bool = False) -> tuple[str, Schedule]:
    """For changes: the week must be this or next, and already opened (drafted).
    unpublished: also refuse a published week, so students only ever see what Ceasar published."""
    week, editable = check_week(week)
    if not editable:
        raise HTTPException(422, "Past weeks can't be changed")
    s = db.get(Schedule, week)
    if not s:
        raise HTTPException(404, "Open the week first")
    if unpublished and s.published_at:
        raise HTTPException(409, "Unpublish first")
    return week, s


@router.get("/{week}")
def get_week(week: str, db: Session = Depends(get_db)):
    """This or next week is drafted the first time it's opened. A past week is only shown, never created."""
    week, editable = check_week(week)
    if editable and not db.get(Schedule, week):
        db.add(Schedule(week=week))
        add_draft(db, week)
        try:
            db.commit()
        except IntegrityError:  # another tab drafted it at the same moment: keep theirs
            db.rollback()
    return week_view(db, week, editable)


@router.post("/{week}/redraft")
def redraft(week: str, db: Session = Depends(get_db)):
    """Start over from the current free hours and rules. Ceasar's edits to this week are lost (the page asks first)."""
    week, _ = open_week(db, week, unpublished=True)
    db.execute(delete(Shift).where(Shift.week == week))
    add_draft(db, week)
    db.commit()
    return week_view(db, week, True)


def check_slots(db: Session, slots: list[int], user_id: int) -> None:
    if any(not 0 <= s < SLOTS for s in slots):
        raise HTTPException(422, f"Slot must be 0 to {SLOTS - 1}")
    u = db.get(User, user_id)
    if not u or u.role != "sa":
        raise HTTPException(404, "No such student")


@router.put("/{week}/shifts/{user_id}")
def add_to_slots(week: str, user_id: int, slot: list[int] = Query(), db: Session = Depends(get_db)):
    """Ceasar puts someone on one or more half hours (?slot=2&slot=3), even if they aren't free or are over the cap: his call.
    All of them are saved, or none."""
    week, _ = open_week(db, week, unpublished=True)
    check_slots(db, slot, user_id)
    # half hours they're already on, or that another tab adds at the same moment, are skipped
    db.execute(insert(Shift).values([{"week": week, "slot": s, "user_id": user_id} for s in set(slot)]).on_conflict_do_nothing())
    db.commit()
    return week_view(db, week, True)


@router.delete("/{week}/shifts/{user_id}")
def remove_from_slots(week: str, user_id: int, slot: list[int] = Query(), db: Session = Depends(get_db)):
    week, _ = open_week(db, week, unpublished=True)
    check_slots(db, slot, user_id)
    db.execute(delete(Shift).where(Shift.week == week, Shift.slot.in_(slot), Shift.user_id == user_id))
    db.commit()
    return week_view(db, week, True)


@router.post("/{week}/publish")
def publish(week: str, tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """Locks the week, freezes everyone's free time for it, and texts the students (the page asks first):
    everyone the first time, only those whose shifts changed on a re-publish.
    The time is the latest publish, so it changes after Unpublish and publish again."""
    week, s = open_week(db, week)
    if s.published_at:  # a stale tab or a double click: never text everyone twice or retake the frozen free time
        raise HTTPException(409, "Already published")
    who, again = to_text(db, week)  # before the free time is retaken: its being there is what says "re-publish"
    db.execute(delete(PostedFree).where(PostedFree.week == week))
    db.add_all(PostedFree(week=week, user_id=uid, slots=slots) for uid, slots in live_free(db, week).items())
    db.execute(delete(PostedShift).where(PostedShift.week == week))
    s.published_at = now()
    db.commit()
    d = date.fromisoformat(week)
    for u in who:
        tasks.add_task(texts.send_text, u.phone, f"Your SA schedule for the week of {d:%b} {d.day} "
                                                 f"{'changed' if again else 'is posted'}. Check it here: {texts.link('/my-shifts')}")
    return week_view(db, week, True)


@router.post("/{week}/unpublish")
def unpublish(week: str, db: Session = Depends(get_db)):
    """Back to a draft Ceasar can edit or redraft; students stop seeing it until he publishes again.
    Saves the shifts as students saw them, so the next publish texts only who changed."""
    week, s = open_week(db, week)
    if not s.published_at:  # a stale tab: saving now would record Ceasar's edits as what students saw
        raise HTTPException(409, "Not published")
    db.execute(delete(PostedShift).where(PostedShift.week == week))
    db.add_all(PostedShift(week=week, slot=sh.slot, user_id=sh.user_id)
               for sh in db.scalars(select(Shift).where(Shift.week == week)))
    s.published_at = None
    db.commit()
    return week_view(db, week, True)


# ── filling a gap by hand ──────────────────────────────────────────────────────
def published_week(db: Session, week: str) -> str:
    """Texting about a gap only makes sense once students can see the week."""
    week, _ = check_week(week)
    s = db.get(Schedule, week)
    if not s or not s.published_at:
        raise HTTPException(409, "Publish first")
    return week


@router.get("/{week}/helpers/{slot}")
def helpers_for(week: str, slot: int, db: Session = Depends(get_db)):
    """Who Text free students would text for the short stretch around `slot`, each with the part they could take."""
    from . import shifts  # here, not at the top: shifts imports this module

    week = published_week(db, week)
    if not 0 <= slot < SLOTS:
        raise HTTPException(422, f"Slot must be 0 to {SLOTS - 1}")
    r = stretch_at(shifts.week_slots(db, week), current_rules(db).need, slot)
    if not r:
        raise HTTPException(409, "That slot is full")
    people = shifts.helpers(db, week, r[0], r[1], exclude=0)
    return {"first": r[0], "last": r[1],
            "people": [{"id": u.id, "name": u.name, "first": a, "last": b} for u, (a, b) in people]}


class TextIn(BaseModel):
    first: int
    last: int
    user_ids: list[int]


@router.post("/{week}/text")
def text_free(week: str, b: TextIn, tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """Text the students Ceasar ticked, if they can still help (someone may have picked it up meanwhile)."""
    from . import shifts

    week = published_week(db, week)
    shifts.check_range(b.first, b.last)
    return {"sent": shifts.text_helpers(tasks, db, week, b.first, b.last, exclude=0, only=set(b.user_ids))}
