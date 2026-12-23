"""Worklog's web routes: projects, members, issues, the board, the backlog and sprints, comments, time, my work and
reports. Everything goes through work_core, the same rules Orbit, its chat and the Claude connector use."""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from . import work_core as core
from .db import get_db
from .models import User, now
from .users import work_user
from .work_models import (ISSUE_TYPES, OPEN, PRIORITIES, STATUSES, WorkChange, WorkComment, WorkIssue, WorkMember, WorkProject, WorkSprint,
                          WorkTime, WorkUpdate)

router = APIRouter(prefix="/api/work")


def ctx_of(user: User) -> core.Ctx:
    return core.Ctx(user, origin="app")


@router.get("/meta")
def meta(user: User = Depends(work_user), db: Session = Depends(get_db)):
    """The fixed lists the screens need, and everyone who can be added to a project."""
    return {"statuses": [{"id": s, "label": lab, "category": cat} for s, lab, cat in STATUSES], "types": list(ISSUE_TYPES),
            "priorities": list(PRIORITIES), "me": {"id": user.id, "name": user.name},
            "people": [{"id": u.id, "name": u.name} for u in db.scalars(select(User).order_by(User.name))]}


# ── projects ──────────────────────────────────────────────────────────────────

class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    key: str | None = None
    description: str = ""
    board: str = "scrum"
    members: list[dict] = []           # [{user_id, role}]


class ProjectEdit(BaseModel):
    name: str | None = None
    description: str | None = None
    board: str | None = None
    status: str | None = None
    summary: str | None = None
    left_off: str | None = None
    next_steps: list[str] | None = None
    color: str | None = None
    owner_id: int | None = None


def _project_full(db: Session, user: User, p: WorkProject) -> dict:
    names = core.user_names(db)
    sprints = db.scalars(select(WorkSprint).where(WorkSprint.project_id == p.id).order_by(WorkSprint.id)).all()
    epics = db.scalars(select(WorkIssue).where(WorkIssue.project_id == p.id, WorkIssue.type == "epic").order_by(WorkIssue.rank)).all()
    labels = sorted({lab for (ls,) in db.execute(select(WorkIssue.labels).where(WorkIssue.project_id == p.id)) for lab in (ls or [])})
    return core.project_dict(db, user, p, names=names) | {
        "members": [{"user_id": u, "name": names.get(u, ""), "role": r} for u, r in core.members(db, p)],
        "sprints": [core.sprint_dict(db, s) for s in sprints],
        "epics": [core.issue_dict(e, {p.id: p.key}, names) for e in epics],
        "labels": labels,
    }


@router.get("/projects")
def projects(user: User = Depends(work_user), db: Session = Depends(get_db)):
    names = core.user_names(db)
    rows = db.scalars(select(WorkProject).where(WorkProject.id.in_(core.visible_ids(user))).order_by(WorkProject.status, WorkProject.name)).all()
    c = core.counts(db, [p.id for p in rows])
    nmem = dict(db.execute(select(WorkMember.project_id, func.count()).where(WorkMember.project_id.in_([p.id for p in rows])).group_by(WorkMember.project_id)).all())
    active = {s.project_id: s.name for s in db.scalars(select(WorkSprint).where(WorkSprint.state == "active", WorkSprint.project_id.in_([p.id for p in rows])))}
    return [core.project_dict(db, user, p, c[p.id], names) | {"people": nmem.get(p.id, 0) + 1, "active_sprint": active.get(p.id)} for p in rows]


@router.post("/projects")
def create_project(b: ProjectIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    ctx = ctx_of(user)
    p = core.create_project(db, ctx, b.name, b.key, b.description, b.board)
    for m in b.members:
        if m.get("user_id") and int(m["user_id"]) != user.id:
            core.set_member(db, ctx, p, int(m["user_id"]), m.get("role") or "editor")
    db.commit()
    return _project_full(db, user, p)


@router.get("/projects/{pid}")
def project(pid: int, user: User = Depends(work_user), db: Session = Depends(get_db)):
    return _project_full(db, user, core.get_project(db, user, pid))


@router.get("/projects/key/{key}")
def project_by_key(key: str, user: User = Depends(work_user), db: Session = Depends(get_db)):
    p = db.scalar(select(WorkProject).where(func.upper(WorkProject.key) == key.upper()))
    if p is None:
        raise HTTPException(404, "Project not found")
    return _project_full(db, user, core.get_project(db, user, p.id))


@router.patch("/projects/{pid}")
def edit_project(pid: int, b: ProjectEdit, user: User = Depends(work_user), db: Session = Depends(get_db)):
    fields = b.model_dump(exclude_unset=True)
    need = "admin" if set(fields) & {"name", "description", "board", "status", "color", "owner_id"} else "edit"
    p = core.get_project(db, user, pid, need)
    core.edit_project(db, ctx_of(user), p, **fields)
    db.commit()
    return _project_full(db, user, p)


@router.delete("/projects/{pid}")
def delete_project(pid: int, user: User = Depends(work_user), db: Session = Depends(get_db)):
    p = core.get_project(db, user, pid)
    if p.owner_id != user.id:
        raise HTTPException(403, "Only the project's lead can delete it.")
    db.execute(delete(WorkChange).where(WorkChange.project_id == pid))
    db.delete(p)
    db.commit()
    return {"ok": True}


class MemberIn(BaseModel):
    role: str | None = "editor"        # None removes


@router.put("/projects/{pid}/members/{uid}")
def set_member(pid: int, uid: int, b: MemberIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    p = core.get_project(db, user, pid)
    core.set_member(db, ctx_of(user), p, uid, b.role)
    db.commit()
    return _project_full(db, user, p)


# ── issues ────────────────────────────────────────────────────────────────────

class IssueIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    type: str = "task"
    status: str = "todo"
    priority: int = 2
    description: str = ""
    assignee_id: int | None = None
    labels: list[str] = []
    points: float | None = None
    estimate_minutes: int | None = None
    sprint_id: int | None = None
    epic_id: int | None = None
    parent_id: int | None = None
    depends_on: list[int] = []
    due: date | None = None
    reviewer_id: int | None = None
    requested_by: int | None = None


class IssueEdit(BaseModel):
    title: str | None = None
    type: str | None = None
    status: str | None = None
    priority: int | None = None
    description: str | None = None
    assignee_id: int | None = None
    labels: list[str] | None = None
    points: float | None = None
    estimate_minutes: int | None = None
    sprint_id: int | None = None
    epic_id: int | None = None
    parent_id: int | None = None
    depends_on: list[int] | None = None
    due: date | None = None
    reviewer_id: int | None = None
    requested_by: int | None = None


NULLABLE = ("assignee_id", "points", "estimate_minutes", "sprint_id", "epic_id", "parent_id", "due", "reviewer_id", "requested_by")


@router.post("/projects/{pid}/issues")
def create_issue(pid: int, b: IssueIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    p = core.get_project(db, user, pid, "edit")
    fields = {k: v for k, v in b.model_dump(exclude={"title"}).items() if v not in (None, [], "") or k == "description"}
    it = core.create_issue(db, ctx_of(user), p, b.title, **fields)
    db.commit()
    return core.issue_dict(it, {p.id: p.key}, core.user_names(db))


@router.get("/issues")
def issues(project_id: int | None = None, assignee: str = "", status: str = "open", type: str = "", q: str = "", sprint_id: int | None = None,
           epic_id: int | None = None, label: str = "", limit: int = 500, user: User = Depends(work_user), db: Session = Depends(get_db)):
    """The issue navigator: filter by project, assignee (me / none / an id), status (open, done, any, or one), type, words, sprint, epic, label."""
    sel = select(WorkIssue).where(WorkIssue.project_id.in_(core.visible_ids(user)))
    if project_id:
        sel = sel.where(WorkIssue.project_id == project_id)
    if assignee == "me":
        sel = sel.where(WorkIssue.assignee_id == user.id)
    elif assignee == "none":
        sel = sel.where(WorkIssue.assignee_id.is_(None))
    elif assignee.isdigit():
        sel = sel.where(WorkIssue.assignee_id == int(assignee))
    if status == "open":
        sel = sel.where(WorkIssue.status.in_(OPEN))
    elif status == "done":
        sel = sel.where(WorkIssue.status.in_(("done", "dropped")))
    elif status and status != "any":
        sel = sel.where(WorkIssue.status == status)
    if type:
        sel = sel.where(WorkIssue.type == type)
    if sprint_id:
        sel = sel.where(WorkIssue.sprint_id == sprint_id)
    if epic_id:
        sel = sel.where(WorkIssue.epic_id == epic_id)
    if label:
        sel = sel.where(WorkIssue.labels.contains([label.lower()]))
    m = core.KEY_RE.match(q or "")
    if m:
        sel = sel.where(WorkIssue.number == int(m[2]), WorkIssue.project_id.in_(select(WorkProject.id).where(func.upper(WorkProject.key) == m[1].upper())))
    else:
        for t in (q or "").lower().split()[:6]:
            sel = sel.where(or_(WorkIssue.title.ilike(f"%{t}%"), WorkIssue.description.ilike(f"%{t}%")))
    rows = db.scalars(sel.order_by(WorkIssue.updated_at.desc()).limit(min(limit, 1000))).all()
    keys = core.keys_of(db, {i.project_id for i in rows})
    names = core.user_names(db)
    return [core.issue_dict(i, keys, names) for i in rows]


@router.get("/issues/{ref}")
def issue(ref: str, user: User = Depends(work_user), db: Session = Depends(get_db)):
    it = core.find_issue(db, user, ref)
    p = db.get(WorkProject, it.project_id)
    names = core.user_names(db)
    keys = {p.id: p.key}
    subs = db.scalars(select(WorkIssue).where(WorkIssue.parent_id == it.id).order_by(WorkIssue.number)).all()
    children = db.scalars(select(WorkIssue).where(WorkIssue.epic_id == it.id).order_by(WorkIssue.rank)).all() if it.type == "epic" else []
    blockers = db.scalars(select(WorkIssue).where(WorkIssue.id.in_(it.depends_on or []))).all()
    blocks = db.scalars(select(WorkIssue).where(WorkIssue.project_id.in_(core.visible_ids(user)), WorkIssue.depends_on.contains([it.id]))).all()
    keys |= core.keys_of(db, {x.project_id for x in [*blockers, *blocks]})
    comments = db.scalars(select(WorkComment).where(WorkComment.issue_id == it.id).order_by(WorkComment.created_at)).all()
    times = db.scalars(select(WorkTime).where(WorkTime.issue_id == it.id).order_by(WorkTime.day.desc(), WorkTime.id.desc())).all()
    hist = db.scalars(select(WorkChange).where(WorkChange.issue_id == it.id).order_by(WorkChange.id.desc()).limit(100)).all()
    r = core.role(db, user, p)
    parent = db.get(WorkIssue, it.parent_id) if it.parent_id else None
    epic = db.get(WorkIssue, it.epic_id) if it.epic_id else None
    from .signal_loop import for_issue                 # the Signal topic this issue was filed from, if any
    return core.issue_dict(it, keys, names) | {
        "signal": for_issue(db, it.id),
        "project": {"id": p.id, "key": p.key, "name": p.name, "board": p.board}, "can_edit": core.allowed(r, "edit"), "can_admin": core.allowed(r, "admin"),
        "sprint": core.sprint_dict(db, db.get(WorkSprint, it.sprint_id)) if it.sprint_id else None,
        "parent": core.issue_dict(parent, keys, names) if parent else None, "epic": core.issue_dict(epic, keys, names) if epic else None,
        "subtasks": [core.issue_dict(s, keys, names) for s in subs], "children": [core.issue_dict(c, keys, names) for c in children],
        "blocked_by": [core.issue_dict(b, keys, names) for b in blockers], "blocks": [core.issue_dict(b, keys, names) for b in blocks],
        "comments": [{"id": c.id, "user_id": c.user_id, "user": names.get(c.user_id, ""), "text": c.text, "origin": c.origin,
                      "created_at": c.created_at, "edited_at": c.edited_at, "mine": c.user_id == user.id} for c in comments],
        "time": [{"id": t.id, "user": names.get(t.user_id, ""), "minutes": t.minutes, "day": t.day, "note": t.note, "mine": t.user_id == user.id} for t in times],
        "time_total": sum(t.minutes for t in times),
        "history": [{"id": h.id, "what": h.what, "actor": h.actor, "before": h.before, "after": h.after, "undone": h.undone,
                     "created_at": h.created_at, "can_undo": not h.undone and h.user_id == user.id} for h in hist],
    }


@router.patch("/issues/{iid}")
def edit_issue(iid: int, b: IssueEdit, user: User = Depends(work_user), db: Session = Depends(get_db)):
    it = core.get_issue(db, user, iid, "edit")
    fields = b.model_dump(exclude_unset=True)
    ctx = ctx_of(user)
    clear = [k for k in NULLABLE if k in fields and fields[k] is None]
    for k in clear:                                           # clearing a field: recorded like any other change
        fields.pop(k)
        if getattr(it, k) is not None:
            core.record(db, ctx, "issue_edited", it.project_id, {k: getattr(it, k)}, {k: None}, issue_id=it.id)
            setattr(it, k, None)
            it.updated_at = now()
    core.edit_issue(db, ctx, it, **fields)
    db.commit()
    p = db.get(WorkProject, it.project_id)
    return core.issue_dict(it, {p.id: p.key}, core.user_names(db)) | {"change_ids": ctx.changes}


@router.delete("/issues/{iid}")
def delete_issue(iid: int, user: User = Depends(work_user), db: Session = Depends(get_db)):
    it = core.get_issue(db, user, iid)
    p = db.get(WorkProject, it.project_id)
    if not (core.allowed(core.role(db, user, p), "admin") or it.reporter_id == user.id):
        raise HTTPException(403, "Only the person who created it, the lead or an admin can delete an issue.")
    db.delete(it)
    db.commit()
    return {"ok": True}


class RankIn(BaseModel):
    issue_id: int
    before_id: int | None = None       # put it just above this issue
    sprint_id: int | None = None       # where it goes (None = backlog)
    move: bool = True                  # False: keep its sprint, only reorder


@router.post("/projects/{pid}/rank")
def rank(pid: int, b: RankIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    """Drag and drop in the backlog: a new place in the order, and maybe a new sprint."""
    p = core.get_project(db, user, pid, "edit")
    it = core.get_issue(db, user, b.issue_id, "edit")
    if it.project_id != p.id:
        raise HTTPException(400, "That issue is in another project.")
    if b.move and it.sprint_id != b.sprint_id:
        if b.sprint_id is None:
            core.record(db, ctx_of(user), "issue_edited", p.id, {"sprint_id": it.sprint_id}, {"sprint_id": None}, issue_id=it.id)
            it.sprint_id = None
        else:
            core.edit_issue(db, ctx_of(user), it, sprint_id=b.sprint_id)
    if b.before_id:
        other = db.get(WorkIssue, b.before_id)
        if other and other.project_id == p.id:
            above = db.scalar(select(func.max(WorkIssue.rank)).where(WorkIssue.project_id == p.id, WorkIssue.rank < other.rank))
            it.rank = ((above if above is not None else other.rank - 2) + other.rank) / 2
    else:
        it.rank = (db.scalar(select(func.max(WorkIssue.rank)).where(WorkIssue.project_id == p.id)) or 0) + 1
    it.updated_at = now()
    db.commit()
    return {"ok": True}


# ── board and backlog ─────────────────────────────────────────────────────────

@router.get("/projects/{pid}/board")
def board(pid: int, sprint_id: int | None = None, user: User = Depends(work_user), db: Session = Depends(get_db)):
    """Scrum: the active (or given) sprint. Kanban: everything open, and what was done in the last two weeks."""
    p = core.get_project(db, user, pid)
    names = core.user_names(db)
    sprint = None
    q = select(WorkIssue).where(WorkIssue.project_id == p.id, WorkIssue.type != "epic")
    if p.board == "scrum":
        sprint = db.get(WorkSprint, sprint_id) if sprint_id else db.scalar(select(WorkSprint).where(WorkSprint.project_id == p.id, WorkSprint.state == "active"))
        if sprint is None or sprint.project_id != p.id:
            return {"project": core.project_dict(db, user, p, names=names), "sprint": None, "issues": []}
        q = q.where(WorkIssue.sprint_id == sprint.id)
    else:
        q = q.where(or_(WorkIssue.status.in_(OPEN), WorkIssue.done_at >= now() - timedelta(days=14)))
    rows = db.scalars(q.order_by(WorkIssue.rank)).all()
    return {"project": core.project_dict(db, user, p, names=names), "sprint": core.sprint_dict(db, sprint) if sprint else None,
            "issues": [core.issue_dict(i, {p.id: p.key}, names) for i in rows]}


@router.get("/projects/{pid}/backlog")
def backlog(pid: int, user: User = Depends(work_user), db: Session = Depends(get_db)):
    p = core.get_project(db, user, pid)
    names = core.user_names(db)
    sprints = db.scalars(select(WorkSprint).where(WorkSprint.project_id == p.id, WorkSprint.state != "closed").order_by(WorkSprint.state != "active", WorkSprint.id)).all()
    rows = db.scalars(select(WorkIssue).where(WorkIssue.project_id == p.id, WorkIssue.type != "epic", WorkIssue.parent_id.is_(None),
                                              or_(WorkIssue.sprint_id.in_([s.id for s in sprints]), and_open(WorkIssue)))
                      .order_by(WorkIssue.rank)).all()
    d = [core.issue_dict(i, {p.id: p.key}, names) for i in rows]
    return {"project": core.project_dict(db, user, p, names=names),
            "sprints": [core.sprint_dict(db, s) | {"issues": [i for i in d if i["sprint_id"] == s.id]} for s in sprints],
            "backlog": [i for i in d if i["sprint_id"] is None]}


def and_open(m):
    return (m.sprint_id.is_(None)) & (m.status.in_(OPEN))


# ── sprints ───────────────────────────────────────────────────────────────────

class SprintIn(BaseModel):
    name: str = ""
    goal: str = ""
    start_date: date | None = None
    end_date: date | None = None


class CompleteIn(BaseModel):
    move_to: int | None = None


def _sprint(db: Session, user: User, sid: int) -> WorkSprint:
    s = db.get(WorkSprint, sid)
    if s is None:
        raise HTTPException(404, "Sprint not found")
    core.get_project(db, user, s.project_id)
    return s


@router.post("/projects/{pid}/sprints")
def create_sprint(pid: int, b: SprintIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    p = core.get_project(db, user, pid, "admin")
    s = core.create_sprint(db, ctx_of(user), p, b.name, b.goal, b.start_date, b.end_date)
    db.commit()
    return core.sprint_dict(db, s)


@router.patch("/sprints/{sid}")
def edit_sprint(sid: int, b: SprintIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    s = _sprint(db, user, sid)
    core.edit_sprint(db, ctx_of(user), s, **b.model_dump(exclude_unset=True))
    db.commit()
    return core.sprint_dict(db, s)


@router.post("/sprints/{sid}/start")
def start_sprint(sid: int, b: SprintIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    s = _sprint(db, user, sid)
    if b.name or b.goal:
        core.edit_sprint(db, ctx_of(user), s, name=b.name or None, goal=b.goal or None)
    core.start_sprint(db, ctx_of(user), s, b.start_date, b.end_date)
    db.commit()
    return core.sprint_dict(db, s)


@router.post("/sprints/{sid}/complete")
def complete_sprint(sid: int, b: CompleteIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    s = _sprint(db, user, sid)
    r = core.complete_sprint(db, ctx_of(user), s, b.move_to)
    db.commit()
    return core.sprint_dict(db, s) | {"result": r}


@router.delete("/sprints/{sid}")
def delete_sprint(sid: int, user: User = Depends(work_user), db: Session = Depends(get_db)):
    s = _sprint(db, user, sid)
    core.get_project(db, user, s.project_id, "admin")
    if s.state != "future":
        raise HTTPException(400, "Only a sprint that hasn't started can be deleted; its issues go back to the backlog.")
    for it in db.scalars(select(WorkIssue).where(WorkIssue.sprint_id == s.id)):
        it.sprint_id = None
    db.delete(s)
    db.commit()
    return {"ok": True}


# ── comments and time ─────────────────────────────────────────────────────────

class CommentIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


@router.post("/issues/{iid}/comments")
def comment(iid: int, b: CommentIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    it = core.get_issue(db, user, iid, "edit")
    core.add_comment(db, ctx_of(user), it, b.text)
    db.commit()
    return issue(str(iid), user, db)


def _own_comment(db: Session, user: User, cid: int) -> WorkComment:
    c = db.get(WorkComment, cid)
    if not c or c.user_id != user.id:
        raise HTTPException(404, "Comment not found")
    return c


@router.patch("/comments/{cid}")
def edit_comment(cid: int, b: CommentIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    c = _own_comment(db, user, cid)
    c.text, c.edited_at = b.text.strip(), now()
    db.commit()
    return {"ok": True}


@router.delete("/comments/{cid}")
def delete_comment(cid: int, user: User = Depends(work_user), db: Session = Depends(get_db)):
    db.delete(_own_comment(db, user, cid))
    db.commit()
    return {"ok": True}


class TimeIn(BaseModel):
    duration: str = Field(min_length=1, max_length=40)   # "1h 30m", "90m", "1.5h"
    day: date | None = None
    note: str = ""


@router.post("/issues/{iid}/time")
def log_time(iid: int, b: TimeIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    it = core.get_issue(db, user, iid, "edit")
    core.log_time(db, ctx_of(user), it, core.parse_duration(b.duration), b.day, b.note)
    db.commit()
    return issue(str(iid), user, db)


@router.delete("/time/{tid}")
def delete_time(tid: int, user: User = Depends(work_user), db: Session = Depends(get_db)):
    t = db.get(WorkTime, tid)
    if not t or t.user_id != user.id:
        raise HTTPException(404, "Not found")
    db.delete(t)
    db.commit()
    return {"ok": True}


@router.get("/timesheet")
def timesheet(week: date | None = None, user: User = Depends(work_user), db: Session = Depends(get_db)):
    """My time for one week (Monday to Sunday), by issue and day."""
    start = (week or date.today())
    start = start - timedelta(days=start.weekday())
    rows = db.scalars(select(WorkTime).where(WorkTime.user_id == user.id, WorkTime.day >= start, WorkTime.day < start + timedelta(days=7))
                      .order_by(WorkTime.day)).all()
    its = {i.id: i for i in db.scalars(select(WorkIssue).where(WorkIssue.id.in_({t.issue_id for t in rows})))} if rows else {}
    keys = core.keys_of(db, {i.project_id for i in its.values()})
    by: dict[int, dict] = {}
    for t in rows:
        i = its[t.issue_id]
        e = by.setdefault(i.id, {"issue_id": i.id, "key": f"{keys[i.project_id]}-{i.number}", "title": i.title, "days": {}, "total": 0, "entries": []})
        e["days"][t.day.isoformat()] = e["days"].get(t.day.isoformat(), 0) + t.minutes
        e["total"] += t.minutes
        e["entries"].append({"id": t.id, "day": t.day, "minutes": t.minutes, "note": t.note})
    return {"from": start, "days": [(start + timedelta(days=d)).isoformat() for d in range(7)], "rows": list(by.values()),
            "total": sum(t.minutes for t in rows)}


@router.get("/my")
def my(user: User = Depends(work_user), db: Session = Depends(get_db)):
    return core.my_work(db, user)


# ── reports ───────────────────────────────────────────────────────────────────

@router.get("/projects/{pid}/reports")
def reports(pid: int, user: User = Depends(work_user), db: Session = Depends(get_db)):
    p = core.get_project(db, user, pid)
    names = core.user_names(db)
    out: dict = {"project": {"id": p.id, "key": p.key, "name": p.name}}
    s = db.scalar(select(WorkSprint).where(WorkSprint.project_id == p.id, WorkSprint.state == "active"))
    if s and s.start_date:
        items = db.scalars(select(WorkIssue).where(WorkIssue.sprint_id == s.id, WorkIssue.parent_id.is_(None))).all()
        weight = (lambda i: i.points or 0) if any(i.points for i in items) else (lambda i: 1)
        total = sum(weight(i) for i in items)
        end = s.end_date or s.start_date + timedelta(days=14)
        days = [(s.start_date + timedelta(days=d)) for d in range((end - s.start_date).days + 1)]
        burn = []
        for d in days:
            if d > date.today():
                burn.append({"day": d.isoformat(), "remaining": None})
                continue
            # done_at comes back in the database's time zone; the sprint's days are this server's local dates
            done = sum(weight(i) for i in items if i.done_at and i.done_at.astimezone().date() <= d)
            burn.append({"day": d.isoformat(), "remaining": total - done})
        out["burndown"] = {"sprint": s.name, "unit": "points" if any(i.points for i in items) else "issues", "total": total, "days": burn}
    closed = db.scalars(select(WorkSprint).where(WorkSprint.project_id == p.id, WorkSprint.state == "closed").order_by(WorkSprint.completed_at.desc()).limit(8)).all()
    out["velocity"] = [{"sprint": c.name, "committed": (c.snapshot or {}).get("start", {}).get("points", 0),
                        "done": (c.snapshot or {}).get("end", {}).get("done_points", 0),
                        "issues_done": (c.snapshot or {}).get("end", {}).get("done", 0)} for c in reversed(closed)]
    since = date.today() - timedelta(days=29)
    created = dict(db.execute(select(func.date(WorkIssue.created_at), func.count()).where(WorkIssue.project_id == p.id, func.date(WorkIssue.created_at) >= since)
                              .group_by(func.date(WorkIssue.created_at))).all())
    resolved = dict(db.execute(select(func.date(WorkIssue.done_at), func.count()).where(WorkIssue.project_id == p.id, func.date(WorkIssue.done_at) >= since)
                               .group_by(func.date(WorkIssue.done_at))).all())
    out["flow"] = [{"day": (since + timedelta(days=d)).isoformat(), "created": created.get(since + timedelta(days=d), 0),
                    "resolved": resolved.get(since + timedelta(days=d), 0)} for d in range(30)]
    load = db.execute(select(WorkIssue.assignee_id, WorkIssue.status, func.count()).where(WorkIssue.project_id == p.id, WorkIssue.status.in_(OPEN))
                      .group_by(WorkIssue.assignee_id, WorkIssue.status)).all()
    people: dict = {}
    for a, st, n in load:
        people.setdefault(a, {"assignee": names.get(a) if a else "Unassigned", "todo": 0, "doing": 0, "review": 0, "blocked": 0})[st] += n
    out["workload"] = list(people.values())
    upd = db.scalars(select(WorkUpdate).where(WorkUpdate.project_id == p.id).order_by(WorkUpdate.created_at.desc()).limit(30)).all()
    out["timeline"] = [core.update_dict(u, names) for u in upd]
    return out
