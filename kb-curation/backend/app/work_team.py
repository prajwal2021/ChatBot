"""Orbit: the team. Who is on it, what each person does, who reports to whom, and how work moves between them.

Each person has a title ("Developer", "GA Dev"), a manager (and optionally a second line, e.g. straight to the director)
and an org role:

  director   makes the calls; sees and manages every project
  scrum      the project manager: hands work out, runs sprints and tickets; sees and manages every project
  lead       has people reporting to them: their reports' work comes to them for review
  member     does the work

Two things follow from it. An issue moved to In review goes to the assignee's manager to check (work_core.edit_issue),
unless a reviewer was named. And work nobody owns yet (a request from the director, anything unassigned) waits in the
intake, which the director and the scrum lead see across every project and hand out.

A person can be on the team before they have a sign-in: an admin adds them by name, they can be assigned work and appear
on the chart, and they get a password later from Settings like any other account.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import work_core as core
from .db import get_db
from .models import User
from .users import work_user
from .work_models import OPEN, WorkIssue, WorkProject

router = APIRouter(prefix="/api/work/team")
ORG_ROLES = ("director", "scrum", "lead", "member")
NO_LOGIN = "!"               # password_hash of someone added to the team who has no sign-in yet (verify_password never matches it)


def team(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.org_role.is_not(None)).order_by(User.name)))


def can_arrange(user: User) -> bool:
    """May add people and change titles, roles and reporting lines."""
    return bool(user.is_admin or user.org_role in core.RUNS_THE_WORK)


def org_text(db: Session) -> str:
    """The team in a few lines, for Claude and the Orbit assistant."""
    people = team(db)
    if not people:
        return ""
    name = {u.id: u.name for u in people}
    lines = []
    for u in people:
        to = [name[m] for m in [u.manager_id, *(u.also_reports_to or [])] if m in name]
        lines.append(f"- {u.name}: {u.title or u.org_role} ({u.org_role})" + (f", reports to {' and '.join(to)}" if to else ""))
    return ("The team (work In review goes to the person's manager; the director and the scrum lead hand out unassigned work):\n"
            + "\n".join(lines))


def person(u: User, counts: dict, doing: dict) -> dict:
    return {"id": u.id, "name": u.name, "title": u.title, "org_role": u.org_role, "manager_id": u.manager_id, "also_reports_to": u.also_reports_to or [],
            "has_login": u.password_hash != NO_LOGIN, "counts": counts.get(u.id, {}), "doing": doing.get(u.id, [])}


@router.get("")
def get_team(user: User = Depends(work_user), db: Session = Depends(get_db)):
    """The chart, with what each person has open in the projects you can see; what waits for your review; your reports'
    work; and, for whoever hands work out, the intake."""
    people = team(db)
    ids = [u.id for u in people]
    vis = core.visible_ids(user)
    names = core.user_names(db)
    counts: dict[int, dict[str, int]] = {}
    for uid, st, n in db.execute(select(WorkIssue.assignee_id, WorkIssue.status, func.count()).where(
            WorkIssue.project_id.in_(vis), WorkIssue.assignee_id.in_(ids), WorkIssue.status.in_(OPEN)).group_by(WorkIssue.assignee_id, WorkIssue.status)):
        counts.setdefault(uid, {})[st] = n
    active = db.scalars(select(WorkIssue).where(WorkIssue.project_id.in_(vis), WorkIssue.assignee_id.in_(ids), WorkIssue.status.in_(("doing", "review", "blocked")))
                        .order_by(WorkIssue.updated_at.desc())).all()
    review = db.scalars(select(WorkIssue).where(WorkIssue.project_id.in_(vis), WorkIssue.reviewer_id == user.id, WorkIssue.status == "review")
                        .order_by(WorkIssue.updated_at)).all()
    hands_out = can_arrange(user)
    intake = db.scalars(select(WorkIssue).where(WorkIssue.project_id.in_(vis), WorkIssue.assignee_id.is_(None), WorkIssue.status.in_(OPEN), WorkIssue.type != "epic")
                        .order_by(WorkIssue.priority.desc(), WorkIssue.created_at).limit(60)).all() if hands_out else []
    keys = core.keys_of(db, {i.project_id for i in [*active, *review, *intake]})
    d = lambda i: core.issue_dict(i, keys, names)
    doing: dict[int, list[dict]] = {}
    for i in active:
        doing.setdefault(i.assignee_id, []).append(d(i))
    reports = [u.id for u in people if u.manager_id == user.id or user.id in (u.also_reports_to or [])]
    projects = [{"id": p.id, "key": p.key, "name": p.name} for p in db.scalars(select(WorkProject).where(WorkProject.id.in_(vis), WorkProject.status == "active").order_by(WorkProject.name))
                if core.allowed(core.role(db, user, p), "edit")]
    return {"people": [person(u, counts, {k: v[:4] for k, v in doing.items()}) for u in people], "me": user.id, "can_arrange": hands_out,
            "others": [{"id": u.id, "name": u.name} for u in db.scalars(select(User).where(User.org_role.is_(None)).order_by(User.name))] if hands_out else [],
            "reports": reports, "review": [d(i) for i in review], "intake": [d(i) for i in intake], "projects": projects, "roles": ORG_ROLES}


class PersonIn(BaseModel):
    name: str | None = Field(default=None, max_length=80)        # new person only
    title: str | None = Field(default=None, max_length=80)
    org_role: str | None = None                                  # "" takes them off the team
    manager_id: int | None = None
    also_reports_to: list[int] | None = None
    no_manager: bool = False


def _arrange(db: Session, u: User, b: PersonIn) -> None:
    if b.title is not None:
        u.title = b.title.strip()
    if b.org_role is not None:
        if b.org_role and b.org_role not in ORG_ROLES:
            raise HTTPException(400, f"Role is one of: {', '.join(ORG_ROLES)}.")
        u.org_role = b.org_role or None
    if b.no_manager:
        u.manager_id = None
    elif b.manager_id is not None:
        m, seen = db.get(User, b.manager_id), set()
        if m is None or m.id == u.id:
            raise HTTPException(400, "Pick someone else as the manager.")
        while m is not None and m.manager_id and m.id not in seen:      # no circles: nobody reports, up the line, to themselves
            seen.add(m.id)
            if m.manager_id == u.id:
                raise HTTPException(400, f"{m.name} already reports up to {u.name}.")
            m = db.get(User, m.manager_id)
        u.manager_id = b.manager_id
    if b.also_reports_to is not None:
        u.also_reports_to = [i for i in dict.fromkeys(b.also_reports_to) if i != u.id and i != u.manager_id and db.get(User, i)]


@router.put("/{uid}")
def arrange(uid: int, b: PersonIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    if not can_arrange(user):
        raise HTTPException(403, "Only an admin, the director or the scrum lead can change the team.")
    u = db.get(User, uid)
    if u is None:
        raise HTTPException(404, "No such person.")
    _arrange(db, u, b)
    db.commit()
    return person(u, {}, {})


@router.post("/people")
def add_person(b: PersonIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    """Someone on the team who has no account yet: they can be assigned work and shown on the chart; they cannot sign in
    until an admin gives them a password."""
    if not user.is_admin:
        raise HTTPException(403, "Only an admin can add people.")
    name = (b.name or "").strip()
    if not name:
        raise HTTPException(400, "Give the person a name.")
    if db.scalar(select(User.id).where(func.lower(User.name) == name.lower())):
        raise HTTPException(400, f"There is already an account named {name}: set their role instead.")
    u = User(name=name, password_hash=NO_LOGIN, must_change_password=True, personal_kb=True, org_role="member")
    db.add(u)
    db.flush()
    _arrange(db, u, b)
    db.commit()
    return person(u, {}, {})


class RequestIn(BaseModel):
    project_id: int
    title: str = Field(min_length=1, max_length=300)
    description: str = ""
    requested_by: int | None = None        # default: you
    priority: int = 2
    due: str | None = None


@router.post("/requests")
def request(b: RequestIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    """Something asked for that nobody owns yet: it waits in the intake until it is handed to someone."""
    p = core.get_project(db, user, b.project_id, "edit")
    fields = {"description": b.description, "priority": b.priority, "requested_by": b.requested_by or user.id, "labels": ["request"]}
    if b.due:
        fields["due"] = b.due
    it = core.create_issue(db, core.Ctx(user), p, b.title, **fields)
    db.commit()
    return core.issue_dict(it, {p.id: p.key}, core.user_names(db))
