"""Notices: the app's own "you should know about this" list, one per person, behind the bell in the side menu.

There is no email here, so this is how the parts of the platform tell a person something happened that is theirs:
an issue assigned to them, a comment on their issue, an article they now own, a visitor's question on their article,
a question passed on from the chatbot, a Signal topic pointing at their article, a re-check result, a review that
is due. Sending a notice never stops the action that caused it."""
from __future__ import annotations

import logging
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .db import get_db
from .models import Chatbot, SnArticle, User, now
from .notice_models import Notice
from .users import current_user

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/notices")


def send(db: Session, user_ids, kind: str, title: str, body: str = "", href: str = "", key: str | None = None,
         skip: int | None = None) -> int:
    """Leave a notice for each of these people (not for `skip`, the one who did it). The caller commits."""
    ids = {u for u in user_ids if u and u != skip}
    if not ids:
        return 0
    try:
        with db.begin_nested():
            if key:
                ids -= set(db.scalars(select(Notice.user_id).where(Notice.key == key, Notice.user_id.in_(ids))))
            for uid in ids:
                db.add(Notice(user_id=uid, kind=kind, title=title[:300], body=(body or "")[:2000], href=href[:300], key=key))
        return len(ids)
    except Exception:  # noqa: BLE001
        log.exception("Notice not sent: %s", title)
        return 0


def named(db: Session, name: str | None) -> int | None:
    """The user id behind an actor name ("Pat", "Pat via Signal"), to leave them out of their own notice."""
    if not name:
        return None
    return db.scalar(select(User.id).where(User.name == name.split(" via ")[0]).limit(1))


def kb_people(db: Session, bot_id: int) -> set[int]:
    """The people who look after a whole knowledge base (it is one of their KBs). Admins are not added: they would
    get every notice of every KB."""
    return {u.id for u in db.scalars(select(User)) if not u.is_admin and bot_id in (u.kb_ids or [])}


def for_article(db: Session, a: SnArticle | None, bot_id: int) -> set[int]:
    """Who hears about something on this article: its owner, else the people of its knowledge base, else (a KB nobody
    looks after yet) the admins, so a visitor's question never lands where no one is told."""
    if a is not None and a.owner_id:
        return {a.owner_id}
    return kb_people(db, bot_id) or {u.id for u in db.scalars(select(User).where(User.is_admin.is_(True)))}


def _due(db: Session, user: User) -> None:
    """A review-by date that has passed becomes a notice the first time its owner looks."""
    today = now().date()
    rows = db.execute(select(SnArticle.id, SnArticle.number, SnArticle.title, SnArticle.review_due, SnArticle.chatbot_id)
                      .where(SnArticle.owner_id == user.id, SnArticle.review_due.is_not(None), SnArticle.review_due <= today,
                             SnArticle.status.in_(("published", "pending_retirement")))).all()
    if not rows:
        return
    keys = dict(db.execute(select(Chatbot.id, Chatbot.key)).all())
    for aid, number, title, due, bot_id in rows:
        send(db, [user.id], "review_due", f"Review due: {number + ' · ' if number else ''}{title or 'Untitled'}",
             f"You set {due.isoformat()} as the day to look at this article again.", f"/{keys.get(bot_id, '')}/servicenow/article/{aid}",
             key=f"due:{aid}:{due.isoformat()}")
    db.commit()


@router.get("")
def mine(limit: int = 30, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _due(db, user)
    rows = db.scalars(select(Notice).where(Notice.user_id == user.id).order_by(Notice.id.desc()).limit(max(1, min(limit, 100)))).all()
    unseen = db.scalar(select(func.count(Notice.id)).where(Notice.user_id == user.id, Notice.seen_at.is_(None))) or 0
    return {"unseen": unseen, "notices": [{"id": n.id, "kind": n.kind, "title": n.title, "body": n.body, "href": n.href,
                                           "seen": n.seen_at is not None, "created_at": n.created_at} for n in rows]}


class SeenBody(BaseModel):
    ids: list[int] | None = None      # None: all of them


@router.post("/seen")
def seen(body: SeenBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = update(Notice).where(Notice.user_id == user.id, Notice.seen_at.is_(None)).values(seen_at=now())
    if body.ids is not None:
        q = q.where(Notice.id.in_(body.ids))
    db.execute(q)
    db.commit()
    return {"ok": True}
