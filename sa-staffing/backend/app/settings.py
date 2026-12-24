"""Ceasar's gap settings: whether open spots are texted out automatically, how late a student can drop a shift,
and whether students can pick up slots that are short of people."""
from __future__ import annotations

from typing import NamedTuple

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .db import get_db
from .models import Settings
from .users import require_manager

router = APIRouter(prefix="/api/settings", dependencies=[Depends(require_manager)])


class Gaps(NamedTuple):
    auto_fill: bool
    notice_hours: int
    allow_pickups: bool


class SettingsIn(BaseModel):
    auto_fill: bool
    notice_hours: int
    allow_pickups: bool


def current_settings(db: Session) -> Gaps:
    """Ceasar's saved values, or the defaults (Manual, no notice, pick-ups on) if he never saved."""
    s = db.get(Settings, 1)
    return Gaps(s.auto_fill, s.notice_hours, s.allow_pickups) if s else Gaps(False, 0, True)


@router.get("")
def get_settings(db: Session = Depends(get_db)):
    return current_settings(db)._asdict()


@router.put("")
def save_settings(b: SettingsIn, db: Session = Depends(get_db)):
    if not 0 <= b.notice_hours <= 72:
        raise HTTPException(422, "Notice must be 0 to 72 hours")
    s = db.get(Settings, 1)
    if not s:
        s = Settings(id=1)
        db.add(s)
    s.auto_fill, s.notice_hours, s.allow_pickups = b.auto_fill, b.notice_hours, b.allow_pickups
    db.commit()
    return b.model_dump()
