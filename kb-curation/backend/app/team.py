"""Team KB: dev team members (users with a team_role) ask about each other's Personal KB work.

Pick one teammate, a role group, or everyone; the answer comes from every project they own or are a member of,
private ones included. Same search and answer as a project chat (personal.run_ask). Team chats live in pk_chats with
no project and `about` saying who they are about; they are private to whoever asked.

Next (details in docs/team-kb-next.md):
- Better answers to broad questions ("what is Sam working on?"), cheapest first: each person's project list in the
  prompt; per-person summaries refreshed on upload; an agent with tools (list projects, search a person, open a
  source, GitHub).
- Roles that change what people see (today manager and member are labels only).
- Several teams (dev, data): move users.team_role to a team_roles(user_id, team, role) table.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .db import get_db
from .models import PkChat, PkMember, PkMessage, PkProject, PkSource, User, now
from .personal import ChatPatch, message_dict, messages, pk_user, run_ask

router = APIRouter(prefix="/api/personal/team")

GROUPS = {"everyone": "Everyone", "manager": "Managers", "member": "Team members"}
NOT_ON_TEAM = "That person is not on the dev team."
USER_ID = re.compile(r"user:([1-9][0-9]{0,8})")   # a plain id that fits the column: no leading zeros, no other digits


def person(db: Session, about: str) -> User | None:
    m = USER_ID.fullmatch(about)
    return db.get(User, int(m[1])) if m else None


def team_user(user: User = Depends(pk_user)) -> User:
    """The signed-in user, if they are on the dev team. Admins too need a role: Team KB reads private work."""
    if not user.team_role:
        raise HTTPException(403, "Team KB is for the dev team.")
    return user


def covered(db: Session, about: str) -> list[User]:
    """The dev team members a pick covers. A person not on the team, unknown or malformed: the same 404."""
    if about.startswith("user:"):
        u = person(db, about)
        if u is None or not u.team_role:
            raise HTTPException(404, NOT_ON_TEAM)
        return [u]
    if about not in GROUPS:
        raise HTTPException(400, "Pick who to ask about.")
    q = select(User).where(User.team_role.is_not(None) if about == "everyone" else User.team_role == about)
    people = list(db.scalars(q))
    if not people:
        raise HTTPException(400, "Nobody on the dev team has that role yet.")
    return people


def projects_of(db: Session, user_ids: list[int]) -> list[int]:
    """Projects these people own or are members of, no repeats."""
    member_of = select(PkMember.project_id).where(PkMember.user_id.in_(user_ids))
    return list(db.scalars(select(PkProject.id).where(or_(PkProject.owner_id.in_(user_ids), PkProject.id.in_(member_of))).order_by(PkProject.id)))


def label(db: Session, about: str) -> str:
    if about in GROUPS:
        return GROUPS[about]
    u = person(db, about)
    return u.name if u else "Someone who left"


def chat_dict(db: Session, c: PkChat) -> dict:
    return {"id": c.id, "title": c.title, "about": c.about, "label": label(db, c.about), "updated_at": c.updated_at}


def my_chat(db: Session, user: User, cid: int) -> PkChat:
    c = db.get(PkChat, cid)
    if c is None or c.about in (None, "me") or c.user_id != user.id:     # someone else's, a project chat or an instant chat: as if missing
        raise HTTPException(404, "That chat does not exist.")
    return c


@router.get("/people")
def people(user: User = Depends(team_user), db: Session = Depends(get_db)):
    """Everyone on the dev team, the caller included, for the Ask about list."""
    rows = db.scalars(select(User).where(User.team_role.is_not(None)).order_by(User.name))
    return [{"id": u.id, "name": u.name, "team_role": u.team_role} for u in rows]


@router.get("/scope")
def scope(about: str, user: User = Depends(team_user), db: Session = Depends(get_db)):
    """How much a pick searches: its projects and their files."""
    ids = projects_of(db, [u.id for u in covered(db, about)])
    files = db.scalar(select(func.count()).select_from(PkSource).where(PkSource.project_id.in_(ids))) or 0
    return {"projects": len(ids), "files": files}


@router.get("/chats")
def chats(user: User = Depends(team_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(PkChat).where(PkChat.user_id == user.id, PkChat.about.is_not(None), PkChat.about != "me").order_by(PkChat.updated_at.desc()).limit(100))
    return [chat_dict(db, c) for c in rows]


@router.get("/chats/{cid}")
def chat(cid: int, user: User = Depends(team_user), db: Session = Depends(get_db)):
    c = my_chat(db, user, cid)
    return {**chat_dict(db, c), "messages": messages(db, c)}


@router.patch("/chats/{cid}")
def edit_chat(cid: int, b: ChatPatch, user: User = Depends(team_user), db: Session = Depends(get_db)):
    """Rename or star one of your Team KB chats."""
    c = my_chat(db, user, cid)
    if b.title is not None:
        if not b.title.strip():
            raise HTTPException(400, "Give the chat a name.")
        c.title = b.title.strip()[:200]
    if b.starred is not None:
        c.starred = b.starred
    db.commit()
    return {"id": c.id, "title": c.title, "starred": c.starred}


@router.delete("/chats/{cid}")
def remove_chat(cid: int, user: User = Depends(team_user), db: Session = Depends(get_db)):
    db.delete(my_chat(db, user, cid))
    db.commit()
    return {"ok": True}


class TeamAskIn(BaseModel):
    about: str
    question: str
    chat_id: int | None = None


@router.post("/ask")
def ask(b: TeamAskIn, user: User = Depends(team_user), db: Session = Depends(get_db)):
    question = b.question.strip()[:4000]
    if not question:
        raise HTTPException(400, "Type a question.")
    c = my_chat(db, user, b.chat_id) if b.chat_id else None
    if c is not None and c.about != b.about:
        raise HTTPException(400, "This chat is about someone else. Start a new chat.")
    ids = projects_of(db, [u.id for u in covered(db, b.about)])
    past = messages(db, c) if c else []
    # shortcut: search loads every chunk of every covered project per question, fine at team size; move to pgvector when slow.
    text, cites = run_ask(db, past, question, ids, None)
    if c is None:
        c = PkChat(project_id=None, user_id=user.id, title=question[:80], about=b.about)
        db.add(c)
        db.flush()
    db.add(PkMessage(chat_id=c.id, user_id=user.id, role="user", content=question))
    reply = PkMessage(chat_id=c.id, user_id=user.id, role="assistant", content=text, citations=cites)
    db.add(reply)
    c.updated_at = now()
    db.commit()
    return {"chat": chat_dict(db, c), "message": message_dict(reply)}
