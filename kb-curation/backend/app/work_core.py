"""The rules of Worklog and Orbit, in one place: who sees what, every change (recorded, so it shows in history and
can be undone), and the reads both use (board, backlog, my work, overview, suggestions, search, memory).

Every caller goes through here: Worklog's screens, Orbit's screens, Orbit's chat, the Claude connector (MCP), the
Claude Code sync and the AI that reads sessions. So a task made by Claude looks and behaves like one made by hand.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .models import User, now
from .work_models import (ISSUE_TYPES, OPEN, PRIORITIES, PROJECT_STATUS, ROLES, STATUS_IDS, STATUSES, UPDATE_KINDS, OrbitFolder,
                          OrbitSession, WorkChange, WorkComment, WorkIssue, WorkMember, WorkProject, WorkSprint, WorkTime, WorkUpdate)

COLORS = ["#2563eb", "#7c3aed", "#db2777", "#ea580c", "#16a34a", "#0891b2", "#ca8a04", "#4f46e5", "#be123c", "#0d9488"]
LABEL = {s[0]: s[1] for s in STATUSES}
CATEGORY = {s[0]: s[2] for s in STATUSES}
KEY_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9]{1,9})-(\d+)\s*$")
NEED = {"view": 0, "edit": 1, "admin": 2}                 # what an action needs
LEVEL = {"viewer": 0, "editor": 1, "admin": 2, "lead": 3}  # what a role gives


@dataclass
class Ctx:
    """Who is acting, from where. Every change made with it is recorded with these; ids collect in `changes`."""
    user: User
    origin: str = "app"                   # app | chat | claude_code | claude_ai | connector | import
    session_id: int | None = None
    via: str = ""                         # "Claude Code", "Orbit chat" …
    changes: list[int] = field(default_factory=list)

    @property
    def actor(self) -> str:
        return f"{self.user.name} via {self.via}" if self.via else self.user.name


# ── who sees what ─────────────────────────────────────────────────────────────

RUNS_THE_WORK = ("director", "scrum")        # org roles that see and manage every project: they hand the work out


def visible_ids(user: User):
    """SQL: ids of the projects this person is in (as lead or member). Nobody sees any other project, except the director
    and the scrum lead, who see them all."""
    if user.org_role in RUNS_THE_WORK:
        return select(WorkProject.id)
    member = select(WorkMember.project_id).where(WorkMember.user_id == user.id)
    return select(WorkProject.id).where(or_(WorkProject.owner_id == user.id, WorkProject.id.in_(member)))


def role(db: Session, user: User, p: WorkProject) -> str | None:
    """lead | admin | editor | viewer | None."""
    if p.owner_id == user.id:
        return "lead"
    r = db.scalar(select(WorkMember.role).where(WorkMember.project_id == p.id, WorkMember.user_id == user.id))
    return "admin" if user.org_role in RUNS_THE_WORK else r


def allowed(r: str | None, need: str) -> bool:
    if r is None:
        return False
    return LEVEL.get(r, -1) >= NEED[need]


def _need(db: Session, user: User, p: WorkProject, need: str) -> WorkProject:
    r = role(db, user, p)
    if r is None:
        raise HTTPException(404, "Project not found")
    if not allowed(r, need):
        raise HTTPException(403, "You can read this project but not change it." if need == "edit" else "Only the project's lead or an admin can do that.")
    return p


def get_project(db: Session, user: User, pid: int, need: str = "view") -> WorkProject:
    p = db.get(WorkProject, pid)
    if p is None:
        raise HTTPException(404, "Project not found")
    return _need(db, user, p, need)


def find_project(db: Session, user: User, ref, need: str = "view") -> WorkProject | None:
    """A project by id, key ("KBC") or (part of) its name, among this person's. None when nothing matches."""
    if ref in (None, ""):
        return None
    s = str(ref).strip()
    if s.isdigit():
        p = db.get(WorkProject, int(s))
        return _need(db, user, p, need) if p and role(db, user, p) else None
    rows = db.scalars(select(WorkProject).where(WorkProject.id.in_(visible_ids(user)))
                      .order_by(WorkProject.owner_id != user.id, WorkProject.last_activity_at.desc())).all()
    low = s.lower()
    for test in (lambda p: p.key.lower() == low, lambda p: p.name.lower() == low, lambda p: low in p.name.lower(),
                 lambda p: all(t in p.name.lower() for t in low.split())):
        hit = next((p for p in rows if test(p)), None)
        if hit:
            return _need(db, user, hit, need)
    return None


def get_issue(db: Session, user: User, iid: int, need: str = "view") -> WorkIssue:
    it = db.get(WorkIssue, iid)
    if it is None:
        raise HTTPException(404, "Issue not found")
    get_project(db, user, it.project_id, need)
    return it


def find_issue(db: Session, user: User, ref, need: str = "view") -> WorkIssue:
    """An issue by key ("KBC-12") or id. 404 when it isn't one this person can see."""
    s = str(ref).strip()
    m = KEY_RE.match(s)
    if m:
        p = db.scalar(select(WorkProject).where(func.upper(WorkProject.key) == m[1].upper()))
        it = db.scalar(select(WorkIssue).where(WorkIssue.project_id == p.id, WorkIssue.number == int(m[2]))) if p else None
        if it is None:
            raise HTTPException(404, f"No issue {s.upper()}")
        get_project(db, user, it.project_id, need)
        return it
    if s.isdigit():
        return get_issue(db, user, int(s), need)
    raise HTTPException(404, f"“{s}” isn't an issue key like KBC-12.")


def find_user(db: Session, ref) -> User | None:
    if ref in (None, ""):
        return None
    s = str(ref).strip()
    if s.isdigit():
        return db.get(User, int(s))
    exact = db.scalar(select(User).where(func.lower(User.name) == s.lower()))
    if exact:
        return exact
    rows = db.scalars(select(User).where(func.lower(User.name).contains(s.lower()))).all()
    return rows[0] if len(rows) == 1 else None


# ── changes (recorded, undoable) ───────────────────────────────────────────────

def _j(v):
    return v.isoformat() if isinstance(v, (date, datetime)) else v


def record(db: Session, ctx: Ctx, what: str, project_id: int | None, before: dict, after: dict, issue_id=None, ref_id=None) -> WorkChange:
    c = WorkChange(user_id=ctx.user.id, actor=ctx.actor, project_id=project_id, issue_id=issue_id, ref_id=ref_id, session_id=ctx.session_id,
                   what=what, before={k: _j(v) for k, v in before.items()}, after={k: _j(v) for k, v in after.items()})
    db.add(c)
    db.flush()
    ctx.changes.append(c.id)
    return c


def touch(p: WorkProject) -> None:
    p.last_activity_at = p.updated_at = now()


def _new_key(db: Session, name: str) -> str:
    words = [w for w in re.findall(r"[A-Za-z0-9]+", name) if w]
    base = ("".join(w[0] for w in words[:4]) if len(words) > 1 else (words[0][:4] if words else "P")).upper()
    base = base if base[0].isalpha() else "P" + base
    base = base[:6] if len(base) >= 2 else (base + "X")
    taken = {k.upper() for k in db.scalars(select(WorkProject.key))}
    if base not in taken:
        return base
    for n in range(2, 1000):
        if f"{base[:7]}{n}" not in taken:
            return f"{base[:7]}{n}"
    raise HTTPException(400, "Choose a project key.")


def create_project(db: Session, ctx: Ctx, name: str, key: str | None = None, description: str = "", board: str = "scrum",
                   summary: str = "", left_off: str = "", next_steps: list[str] | None = None) -> WorkProject:
    name = (name or "").strip()[:200]
    if not name:
        raise HTTPException(400, "Give the project a name.")
    if key:
        key = key.strip().upper()
        if not re.fullmatch(r"[A-Z][A-Z0-9]{1,9}", key):
            raise HTTPException(400, "A key is 2-10 letters or digits, starting with a letter (like KBC).")
        if db.scalar(select(WorkProject.id).where(func.upper(WorkProject.key) == key)):
            raise HTTPException(409, f"The key {key} is taken.")
    else:
        key = _new_key(db, name)
    n = db.scalar(select(func.count()).select_from(WorkProject)) or 0
    p = WorkProject(key=key, name=name, description=(description or "").strip(), owner_id=ctx.user.id, board=board if board in ("scrum", "kanban") else "scrum",
                    summary=(summary or "").strip(), left_off=(left_off or "").strip(),
                    next_steps=[s.strip() for s in (next_steps or []) if s and s.strip()][:10], color=COLORS[n % len(COLORS)])
    db.add(p)
    db.flush()
    record(db, ctx, "project_created", p.id, {}, {"name": p.name, "key": p.key})
    return p


PROJECT_FIELDS = ("name", "description", "board", "status", "summary", "left_off", "next_steps", "color", "owner_id")


def edit_project(db: Session, ctx: Ctx, p: WorkProject, **fields) -> bool:
    before, after = {}, {}
    for k, v in fields.items():
        if k not in PROJECT_FIELDS or v is None:
            continue
        if k == "status" and v not in PROJECT_STATUS:
            raise HTTPException(400, f"Status is one of: {', '.join(PROJECT_STATUS)}.")
        if k == "board" and v not in ("scrum", "kanban"):
            raise HTTPException(400, "Board is scrum or kanban.")
        if k == "owner_id":
            if p.owner_id != ctx.user.id:
                raise HTTPException(403, "Only the lead can hand the project over.")
            if not db.get(User, v):
                raise HTTPException(400, "No such person.")
        if k == "next_steps":
            v = [str(s).strip() for s in v if str(s).strip()][:10]
        elif isinstance(v, str):
            v = v.strip()
        if k == "name" and not v:
            raise HTTPException(400, "Give the project a name.")
        if getattr(p, k) != v:
            before[k], after[k] = getattr(p, k), v
            setattr(p, k, v)
    if not after:
        return False
    if "owner_id" in after:                                  # the old lead stays on as an admin
        set_member(db, ctx, p, before["owner_id"], "admin", _check=False)
        db.query(WorkMember).filter(WorkMember.project_id == p.id, WorkMember.user_id == p.owner_id).delete()
    touch(p)
    record(db, ctx, "project_edited", p.id, before, after)
    return True


def set_member(db: Session, ctx: Ctx, p: WorkProject, user_id: int, new_role: str | None, _check: bool = True) -> None:
    """Add, change or remove (new_role None) a member."""
    if _check and not allowed(role(db, ctx.user, p), "admin"):
        raise HTTPException(403, "Only the project's lead or an admin can change who is in it.")
    if user_id == p.owner_id:
        if _check:
            raise HTTPException(400, "That's the project's lead.")
        return
    if new_role is not None and new_role not in ROLES:
        raise HTTPException(400, f"Role is one of: {', '.join(ROLES)}.")
    if not db.get(User, user_id):
        raise HTTPException(400, "No such person.")
    m = db.scalar(select(WorkMember).where(WorkMember.project_id == p.id, WorkMember.user_id == user_id))
    before = {"role": m.role} if m else {}
    if new_role is None:
        if m:
            db.delete(m)
    elif m:
        m.role = new_role
    else:
        db.add(WorkMember(project_id=p.id, user_id=user_id, role=new_role))
    if before.get("role") != new_role:
        db.flush()
        record(db, ctx, "member_set", p.id, before | {"user_id": user_id}, {"role": new_role, "user_id": user_id})


def members(db: Session, p: WorkProject) -> list[tuple[int, str]]:
    return [(p.owner_id, "lead")] + [(m.user_id, m.role) for m in db.scalars(select(WorkMember).where(WorkMember.project_id == p.id))]


ISSUE_FIELDS = ("title", "description", "type", "status", "priority", "assignee_id", "labels", "points", "estimate_minutes",
                "sprint_id", "epic_id", "parent_id", "depends_on", "due", "rank", "reviewer_id", "requested_by")


def _clean(db: Session, ctx: Ctx, p: WorkProject, fields: dict, it: WorkIssue | None = None) -> dict:
    out = {}
    for k, v in fields.items():
        if k not in ISSUE_FIELDS:
            continue
        if k == "type" and v not in ISSUE_TYPES:
            raise HTTPException(400, f"Type is one of: {', '.join(ISSUE_TYPES)}.")
        if k == "status":
            v = {"in progress": "doing", "in_progress": "doing", "to do": "todo", "in review": "review", "won't do": "dropped",
                 "wont do": "dropped", "closed": "done", "open": "todo"}.get(str(v).lower(), str(v).lower())
            if v not in STATUS_IDS:
                raise HTTPException(400, f"Status is one of: {', '.join(STATUS_IDS)}.")
        if k == "priority":
            if isinstance(v, str) and not v.isdigit():
                names = [x.lower() for x in PRIORITIES]
                if v.lower() not in names:
                    raise HTTPException(400, f"Priority is one of: {', '.join(PRIORITIES)}.")
                v = names.index(v.lower())
            v = max(0, min(4, int(v)))
        if k == "due" and isinstance(v, str):
            v = date.fromisoformat(v[:10]) if v.strip() else None
        if k == "labels":
            v = sorted({str(x).strip().lower()[:40] for x in v if str(x).strip()})[:20]
        if k == "depends_on":
            v = sorted({int(x) for x in v if int(x) != (it.id if it else 0)})
        if k == "points" and v is not None:
            v = float(v)
        if k in ("title", "description") and isinstance(v, str):
            v = v.strip()
        if k in ("reviewer_id", "requested_by") and v is not None and not db.get(User, int(v)):
            raise HTTPException(400, "No such person.")
        if k == "assignee_id" and v is not None:
            u = db.get(User, int(v))
            if not u:
                raise HTTPException(400, "No such person to assign.")
            if role(db, u, p) is None:                       # assigning someone brings them into the project
                set_member(db, ctx, p, u.id, "editor", _check=False)
        if k == "sprint_id" and v is not None:
            s = db.get(WorkSprint, int(v))
            if not s or s.project_id != p.id or s.state == "closed":
                raise HTTPException(400, "Pick an open sprint of this project.")
        if k in ("epic_id", "parent_id") and v is not None:
            other = db.get(WorkIssue, int(v))
            if not other or other.project_id != p.id or (it and other.id == it.id):
                raise HTTPException(400, "Pick an issue of the same project.")
            if k == "epic_id" and other.type != "epic":
                raise HTTPException(400, f"{p.key}-{other.number} isn't an epic.")
        out[k] = v
    return out


def _tell(db: Session, ctx: Ctx, p: WorkProject, it: WorkIssue, user_ids, kind: str, title: str, body: str = "") -> None:
    """A notice (the bell) for the people an issue change concerns, never for the one who made it."""
    from . import notices
    notices.send(db, user_ids, kind, title, body, f"/work/i/{p.key}-{it.number}", skip=ctx.user.id)


def create_issue(db: Session, ctx: Ctx, p: WorkProject, title: str, **fields) -> WorkIssue:
    title = (title or "").strip()[:300]
    if not title:
        raise HTTPException(400, "Give the issue a title.")
    f = _clean(db, ctx, p, fields)
    if f.get("parent_id") and f.get("type", "task") == "task":
        f["type"] = "subtask"
    p.issue_seq += 1
    top = db.scalar(select(func.max(WorkIssue.rank)).where(WorkIssue.project_id == p.id)) or 0
    it = WorkIssue(project_id=p.id, number=p.issue_seq, title=title, reporter_id=ctx.user.id, created_by=ctx.actor, session_id=ctx.session_id,
                   rank=top + 1, **{k: v for k, v in f.items() if k != "rank"})
    if it.status == "done":
        it.done_at = now()
    db.add(it)
    db.flush()
    touch(p)
    record(db, ctx, "issue_created", p.id, {}, {"key": f"{p.key}-{it.number}", "title": it.title, "status": it.status, "type": it.type}, issue_id=it.id)
    _tell(db, ctx, p, it, [it.assignee_id], "assigned", f"{ctx.actor} assigned you {p.key}-{it.number}: {it.title}")
    return it


def edit_issue(db: Session, ctx: Ctx, it: WorkIssue, **fields) -> bool:
    p = db.get(WorkProject, it.project_id)
    f = _clean(db, ctx, p, fields, it)
    if "title" in f and not f["title"]:
        raise HTTPException(400, "Give the issue a title.")
    before, after = {}, {}
    for k, v in f.items():
        if getattr(it, k) != v:
            before[k], after[k] = getattr(it, k), v
            setattr(it, k, v)
    if not after:
        return False
    if "status" in after:
        it.done_at = now() if CATEGORY[it.status] == "done" else None
    it.updated_at = now()
    touch(p)
    record(db, ctx, "issue_edited", p.id, before, after, issue_id=it.id)
    if after.get("assignee_id"):
        _tell(db, ctx, p, it, [it.assignee_id], "assigned", f"{ctx.actor} assigned you {p.key}-{it.number}: {it.title}")
    if after.get("status") == "review":                      # work goes to the person's lead to check, unless someone was named
        if it.reviewer_id is None and it.assignee_id:
            lead = db.scalar(select(User.manager_id).where(User.id == it.assignee_id))
            if lead and lead != it.assignee_id:
                it.reviewer_id = lead
        _tell(db, ctx, p, it, [it.reviewer_id], "review", f"{p.key}-{it.number} is ready for your review: {it.title}")
    if after.get("reviewer_id") and it.status == "review" and "status" not in after:
        _tell(db, ctx, p, it, [it.reviewer_id], "review", f"{p.key}-{it.number} is ready for your review: {it.title}")
    if "status" in after and CATEGORY[it.status] == "done":
        _tell(db, ctx, p, it, [it.reporter_id], "done", f"{p.key}-{it.number} is done: {it.title}")
    return True


def add_update(db: Session, ctx: Ctx, p: WorkProject, text: str, kind: str = "progress", issue_id: int | None = None) -> WorkUpdate:
    text = (text or "").strip()
    if not text:
        raise HTTPException(400, "The update is empty.")
    u = WorkUpdate(project_id=p.id, user_id=ctx.user.id, issue_id=issue_id, kind=kind if kind in UPDATE_KINDS else "note",
                   text=text[:4000], origin=ctx.origin, session_id=ctx.session_id)
    db.add(u)
    db.flush()
    touch(p)
    record(db, ctx, "update_added", p.id, {}, {"kind": u.kind, "text": u.text[:200]}, issue_id=issue_id, ref_id=u.id)
    return u


def add_comment(db: Session, ctx: Ctx, it: WorkIssue, text: str) -> WorkComment:
    text = (text or "").strip()
    if not text:
        raise HTTPException(400, "The comment is empty.")
    c = WorkComment(issue_id=it.id, user_id=ctx.user.id, text=text[:8000], origin=ctx.origin)
    db.add(c)
    it.updated_at = now()
    db.flush()
    touch(db.get(WorkProject, it.project_id))
    record(db, ctx, "comment_added", it.project_id, {}, {"text": c.text[:200]}, issue_id=it.id, ref_id=c.id)
    p = db.get(WorkProject, it.project_id)
    _tell(db, ctx, p, it, [it.assignee_id, it.reporter_id], "comment", f"{ctx.actor} commented on {p.key}-{it.number}: {it.title}", c.text[:400])
    return c


def log_time(db: Session, ctx: Ctx, it: WorkIssue, minutes: int, day: date | None = None, note: str = "") -> WorkTime:
    minutes = int(minutes)
    if minutes <= 0 or minutes > 24 * 60:
        raise HTTPException(400, "Log between 1 minute and 24 hours.")
    t = WorkTime(issue_id=it.id, user_id=ctx.user.id, minutes=minutes, day=day or date.today(), note=(note or "").strip()[:1000], origin=ctx.origin)
    db.add(t)
    db.flush()
    touch(db.get(WorkProject, it.project_id))
    record(db, ctx, "time_logged", it.project_id, {}, {"minutes": minutes, "day": t.day}, issue_id=it.id, ref_id=t.id)
    return t


def parse_duration(s) -> int:
    """"1h 30m", "90m", "1.5h", "2d" (8h days), 45 → minutes."""
    if isinstance(s, (int, float)):
        return int(s)
    txt = str(s).strip().lower()
    if txt.isdigit():
        return int(txt)
    total, found = 0.0, False
    for n, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(d|h|m)", txt):
        found = True
        total += float(n) * {"d": 480, "h": 60, "m": 1}[unit]
    if not found:
        raise HTTPException(400, "Say how long like 1h 30m, 90m or 1.5h.")
    return int(round(total))


# ── sprints ───────────────────────────────────────────────────────────────────

def create_sprint(db: Session, ctx: Ctx, p: WorkProject, name: str = "", goal: str = "", start: date | None = None, end: date | None = None) -> WorkSprint:
    _need(db, ctx.user, p, "admin")
    n = (db.scalar(select(func.count()).select_from(WorkSprint).where(WorkSprint.project_id == p.id)) or 0) + 1
    s = WorkSprint(project_id=p.id, name=(name or f"{p.key} Sprint {n}").strip()[:120], goal=(goal or "").strip(), start_date=start, end_date=end)
    db.add(s)
    db.flush()
    touch(p)
    record(db, ctx, "sprint_created", p.id, {}, {"name": s.name}, ref_id=s.id)
    return s


def _sprint_stats(db: Session, s: WorkSprint) -> dict:
    rows = db.scalars(select(WorkIssue).where(WorkIssue.sprint_id == s.id, WorkIssue.parent_id.is_(None))).all()
    done = [i for i in rows if CATEGORY[i.status] == "done"]
    return {"issues": len(rows), "done": len(done), "points": sum(i.points or 0 for i in rows), "done_points": sum(i.points or 0 for i in done)}


def edit_sprint(db: Session, ctx: Ctx, s: WorkSprint, **fields) -> None:
    p = _need(db, ctx.user, db.get(WorkProject, s.project_id), "admin")
    before, after = {}, {}
    for k in ("name", "goal", "start_date", "end_date"):
        if k in fields and fields[k] is not None and getattr(s, k) != fields[k]:
            before[k], after[k] = getattr(s, k), fields[k]
            setattr(s, k, fields[k])
    if after:
        touch(p)
        record(db, ctx, "sprint_edited", p.id, before, after, ref_id=s.id)


def start_sprint(db: Session, ctx: Ctx, s: WorkSprint, start: date | None = None, end: date | None = None) -> None:
    p = _need(db, ctx.user, db.get(WorkProject, s.project_id), "admin")
    if s.state != "future":
        raise HTTPException(400, "Only a sprint that hasn't started can be started.")
    if db.scalar(select(WorkSprint.id).where(WorkSprint.project_id == p.id, WorkSprint.state == "active")):
        raise HTTPException(400, "Another sprint is active. Complete it first.")
    before = {"state": s.state, "start_date": s.start_date, "end_date": s.end_date}
    s.state, s.started_at = "active", now()
    s.start_date = start or s.start_date or date.today()
    s.end_date = end or s.end_date or s.start_date + timedelta(days=14)
    s.snapshot = {"start": _sprint_stats(db, s)}
    touch(p)
    record(db, ctx, "sprint_edited", p.id, before, {"state": "active", "start_date": s.start_date, "end_date": s.end_date}, ref_id=s.id)


def complete_sprint(db: Session, ctx: Ctx, s: WorkSprint, move_to: int | None = None) -> dict:
    """Close the sprint. Issues not done go to `move_to` (another open sprint) or back to the backlog."""
    p = _need(db, ctx.user, db.get(WorkProject, s.project_id), "admin")
    if s.state != "active":
        raise HTTPException(400, "Only the active sprint can be completed.")
    if move_to:
        nxt = db.get(WorkSprint, move_to)
        if not nxt or nxt.project_id != p.id or nxt.state == "closed" or nxt.id == s.id:
            raise HTTPException(400, "Move the open issues to a sprint that hasn't closed.")
    stats = _sprint_stats(db, s)
    moved = 0
    for it in db.scalars(select(WorkIssue).where(WorkIssue.sprint_id == s.id)):
        if CATEGORY[it.status] != "done":
            edit_issue(db, ctx, it, sprint_id=move_to)
            moved += 1
    s.state, s.completed_at = "closed", now()
    s.snapshot = (s.snapshot or {}) | {"end": stats}
    touch(p)
    record(db, ctx, "sprint_edited", p.id, {"state": "active"}, {"state": "closed"}, ref_id=s.id)
    return stats | {"moved": moved}


# ── undo ──────────────────────────────────────────────────────────────────────

def undo(db: Session, user: User, change_ids: list[int]) -> int:
    """Reverse these changes, newest first. Only the person who made them, or the project's lead, may."""
    done = 0
    rows = db.scalars(select(WorkChange).where(WorkChange.id.in_(change_ids), WorkChange.undone.is_(False)).order_by(WorkChange.id.desc())).all()
    for c in rows:
        p = db.get(WorkProject, c.project_id) if c.project_id else None
        if c.user_id != user.id and not (p and p.owner_id == user.id):
            continue
        if c.what == "project_created" and p:
            db.delete(p)
        elif c.what == "project_edited" and p:
            for k, v in c.before.items():
                setattr(p, k, v)
        elif c.what == "member_set" and p:
            m = db.scalar(select(WorkMember).where(WorkMember.project_id == p.id, WorkMember.user_id == c.after.get("user_id")))
            if c.before.get("role"):
                if m:
                    m.role = c.before["role"]
                else:
                    db.add(WorkMember(project_id=p.id, user_id=c.after["user_id"], role=c.before["role"]))
            elif m:
                db.delete(m)
        elif c.what == "issue_created" and c.issue_id:
            it = db.get(WorkIssue, c.issue_id)
            if it:
                db.delete(it)
        elif c.what == "issue_edited" and c.issue_id:
            it = db.get(WorkIssue, c.issue_id)
            if it:
                for k, v in c.before.items():
                    setattr(it, k, date.fromisoformat(v) if k == "due" and v else v)
                it.done_at = now() if CATEGORY.get(it.status) == "done" else None
        elif c.what in ("update_added", "comment_added", "time_logged", "sprint_created") and c.ref_id:
            row = db.get({"update_added": WorkUpdate, "comment_added": WorkComment, "time_logged": WorkTime, "sprint_created": WorkSprint}[c.what], c.ref_id)
            if row:
                db.delete(row)
        elif c.what == "sprint_edited" and c.ref_id:
            s = db.get(WorkSprint, c.ref_id)
            if s:
                for k, v in c.before.items():
                    setattr(s, k, date.fromisoformat(v) if k.endswith("_date") and v else v)
        c.undone = True
        done += 1
    db.flush()
    return done


# ── reading ───────────────────────────────────────────────────────────────────

def user_names(db: Session) -> dict[int, str]:
    return dict(db.execute(select(User.id, User.name)).all())


def counts(db: Session, ids: list[int]) -> dict[int, dict[str, int]]:
    out: dict[int, dict[str, int]] = {i: {s: 0 for s in STATUS_IDS} for i in ids}
    if ids:
        for pid, st, n in db.execute(select(WorkIssue.project_id, WorkIssue.status, func.count()).where(WorkIssue.project_id.in_(ids))
                                     .group_by(WorkIssue.project_id, WorkIssue.status)):
            out[pid][st] = n
    return out


def project_dict(db: Session, user: User, p: WorkProject, c: dict | None = None, names: dict | None = None) -> dict:
    names = names or user_names(db)
    r = role(db, user, p)
    return {"id": p.id, "key": p.key, "name": p.name, "description": p.description, "owner_id": p.owner_id, "owner": names.get(p.owner_id, ""),
            "board": p.board, "status": p.status, "summary": p.summary, "left_off": p.left_off, "next_steps": p.next_steps or [],
            "color": p.color or COLORS[p.id % len(COLORS)], "role": r, "mine": p.owner_id == user.id, "can_edit": allowed(r, "edit"),
            "can_admin": allowed(r, "admin"), "last_activity_at": p.last_activity_at, "created_at": p.created_at,
            "counts": c if c is not None else counts(db, [p.id])[p.id]}


def issue_dict(it: WorkIssue, keys: dict[int, str], names: dict[int, str]) -> dict:
    k = keys.get(it.project_id, "?")
    return {"id": it.id, "key": f"{k}-{it.number}", "project_id": it.project_id, "number": it.number, "type": it.type, "title": it.title,
            "description": it.description, "status": it.status, "status_label": LABEL[it.status], "category": CATEGORY[it.status],
            "priority": it.priority, "assignee_id": it.assignee_id, "assignee": names.get(it.assignee_id) if it.assignee_id else None,
            "reporter_id": it.reporter_id, "reporter": names.get(it.reporter_id) if it.reporter_id else None, "labels": it.labels or [],
            "points": it.points, "estimate_minutes": it.estimate_minutes, "sprint_id": it.sprint_id, "epic_id": it.epic_id,
            "parent_id": it.parent_id, "depends_on": it.depends_on or [], "due": it.due.isoformat() if it.due else None, "rank": it.rank,
            "reviewer_id": it.reviewer_id, "reviewer": names.get(it.reviewer_id) if it.reviewer_id else None,
            "requested_by": it.requested_by, "requester": names.get(it.requested_by) if it.requested_by else None,
            "created_by": it.created_by, "session_id": it.session_id, "created_at": it.created_at, "updated_at": it.updated_at, "done_at": it.done_at}


def keys_of(db: Session, ids) -> dict[int, str]:
    return dict(db.execute(select(WorkProject.id, WorkProject.key).where(WorkProject.id.in_(list(ids)))).all()) if ids else {}


def sprint_dict(db: Session, s: WorkSprint) -> dict:
    return {"id": s.id, "project_id": s.project_id, "name": s.name, "goal": s.goal, "state": s.state, "start_date": s.start_date,
            "end_date": s.end_date, "started_at": s.started_at, "completed_at": s.completed_at, "snapshot": s.snapshot or {},
            "stats": _sprint_stats(db, s)}


def update_dict(u: WorkUpdate, names: dict) -> dict:
    return {"id": u.id, "project_id": u.project_id, "user_id": u.user_id, "user": names.get(u.user_id, ""), "issue_id": u.issue_id,
            "kind": u.kind, "text": u.text, "origin": u.origin, "session_id": u.session_id, "created_at": u.created_at}


def suggestions(db: Session, user: User, items: list[WorkIssue], projects: dict[int, WorkProject], limit: int = 8) -> list[dict]:
    """"Start here": what most deserves attention in this person's open work. Plain rules, instant."""
    t = now()
    today = t.date()
    keys = {pid: p.key for pid, p in projects.items()}
    mine = [i for i in items if i.assignee_id == user.id or (i.assignee_id is None and projects[i.project_id].owner_id == user.id)]
    waited: dict[int, list[WorkIssue]] = {}
    for i in items:
        if i.status in OPEN:
            for d in i.depends_on or []:
                waited.setdefault(d, []).append(i)
    out = []
    for i in mine:
        if i.status not in OPEN or projects[i.project_id].status in ("done", "archived") or i.type == "epic":
            continue
        age = (t - (i.updated_at or i.created_at)).days
        if i.id in waited:
            n = len(waited[i.id])
            out.append((90 + i.priority * 2, "unblocks", f"{n} issue{'s wait' if n > 1 else ' waits'} for this", i))
        if i.status == "blocked":
            out.append((80 + i.priority * 2, "blocked", f"Blocked for {age} day{'s' if age != 1 else ''}" if age else "Blocked", i))
        if i.due and i.due < today:
            out.append((85, "overdue", f"Was due {i.due:%b %-d}", i))
        elif i.due and (i.due - today).days <= 3:
            out.append((70, "due", "Due today" if i.due == today else f"Due {i.due:%a %b %-d}", i))
        if i.status == "review":
            out.append((65, "review", "Waiting in review", i))
        if i.status == "doing" and age >= 3:
            out.append((60, "stale", f"In progress, untouched for {age} days", i))
        if i.status == "todo" and i.priority >= 3:
            out.append((50 + i.priority * 4, "priority", PRIORITIES[i.priority], i))
    seen, picked = set(), []
    for score, kind, reason, i in sorted(out, key=lambda x: -x[0]):
        if i.id not in seen:
            seen.add(i.id)
            picked.append({"kind": kind, "reason": reason, "issue_id": i.id, "key": f"{keys[i.project_id]}-{i.number}", "title": i.title,
                           "project_id": i.project_id, "project": projects[i.project_id].name, "score": score})
    open_by_p = {i.project_id for i in items if i.status in OPEN}
    for p in projects.values():
        if p.owner_id == user.id and p.status == "active" and (t - p.last_activity_at).days >= 7 and p.id in open_by_p:
            picked.append({"kind": "quiet", "reason": f"No activity for {(t - p.last_activity_at).days} days", "issue_id": None, "key": p.key,
                           "title": p.name, "project_id": p.id, "project": p.name, "score": 40})
    return sorted(picked, key=lambda s: -s["score"])[:limit]


def overview(db: Session, user: User) -> dict:
    """Everything Orbit's god's-eye view draws."""
    names = user_names(db)
    projects = {p.id: p for p in db.scalars(select(WorkProject).where(WorkProject.id.in_(visible_ids(user)), WorkProject.status != "archived"))}
    ids = list(projects)
    since = now() - timedelta(days=14)
    items = db.scalars(select(WorkIssue).where(WorkIssue.project_id.in_(ids), or_(WorkIssue.status.in_(OPEN), WorkIssue.done_at >= since))
                       .limit(3000)).all() if ids else []
    c = counts(db, ids)
    mem = db.execute(select(WorkMember.project_id, WorkMember.user_id).where(WorkMember.project_id.in_(ids))).all() if ids else []
    people_ids = {user.id} | {p.owner_id for p in projects.values()} | {u for _, u in mem} | {i.assignee_id for i in items if i.assignee_id}
    acts = db.scalars(select(WorkUpdate).where(WorkUpdate.project_id.in_(ids)).order_by(WorkUpdate.created_at.desc()).limit(40)).all() if ids else []
    keys = {pid: p.key for pid, p in projects.items()}
    by_id = {i.id: i for i in items}
    waiting = []
    for i in items:
        if i.assignee_id != user.id or i.status not in OPEN:
            continue
        for d in i.depends_on or []:
            dep = by_id.get(d)
            if dep and dep.status in OPEN and dep.assignee_id != user.id:
                waiting.append({"issue_id": i.id, "key": f"{keys[i.project_id]}-{i.number}", "title": i.title, "waits_for": dep.title,
                                "waits_for_key": f"{keys[dep.project_id]}-{dep.number}", "owner": names.get(dep.assignee_id, "nobody yet")})
    active = {s.project_id: s.name for s in db.scalars(select(WorkSprint).where(WorkSprint.state == "active", WorkSprint.project_id.in_(ids)))} if ids else {}
    recent = sorted((p for p in projects.values() if allowed(role(db, user, p), "edit") and p.status in ("active", "paused")),
                    key=lambda p: p.last_activity_at, reverse=True)
    return {
        "me": {"id": user.id, "name": user.name},
        "people": [{"id": p, "name": names.get(p, ""), "me": p == user.id} for p in sorted(people_ids, key=lambda p: (p != user.id, names.get(p, "")))],
        "projects": [project_dict(db, user, p, c[p.id], names) | {"members": [u for pid, u in mem if pid == p.id], "active_sprint": active.get(p.id)}
                     for p in projects.values()],
        "issues": [issue_dict(i, keys, names) for i in items],
        "left_off": [{"project_id": p.id, "key": p.key, "name": p.name, "left_off": p.left_off, "next_steps": (p.next_steps or [])[:3],
                      "last_activity_at": p.last_activity_at} for p in recent[:6]],
        "suggestions": suggestions(db, user, list(items), projects),
        "waiting_on_others": waiting[:10],
        "activity": [update_dict(u, names) | {"project": projects[u.project_id].name, "key": keys[u.project_id]} for u in acts],
        "inbox_waiting": db.scalar(select(func.count()).select_from(OrbitSession).where(OrbitSession.user_id == user.id, OrbitSession.status == "waiting")) or 0,
    }


def my_work(db: Session, user: User) -> dict:
    """Worklog's "My work": what is assigned to me, and the time I logged this week."""
    names = user_names(db)
    vis = visible_ids(user)
    items = db.scalars(select(WorkIssue).where(WorkIssue.project_id.in_(vis), WorkIssue.assignee_id == user.id,
                                               or_(WorkIssue.status.in_(OPEN), WorkIssue.done_at >= now() - timedelta(days=7)))
                       .order_by(WorkIssue.priority.desc(), WorkIssue.updated_at.desc())).all()
    keys = keys_of(db, {i.project_id for i in items})
    monday = date.today() - timedelta(days=date.today().weekday())
    times = db.execute(select(WorkTime.day, func.sum(WorkTime.minutes)).where(WorkTime.user_id == user.id, WorkTime.day >= monday)
                       .group_by(WorkTime.day)).all()
    reported = db.scalars(select(WorkIssue).where(WorkIssue.project_id.in_(vis), WorkIssue.reporter_id == user.id, WorkIssue.assignee_id != user.id,
                                                  WorkIssue.status.in_(OPEN)).order_by(WorkIssue.updated_at.desc()).limit(30)).all()
    keys |= keys_of(db, {i.project_id for i in reported})
    return {"issues": [issue_dict(i, keys, names) for i in items], "reported": [issue_dict(i, keys, names) for i in reported],
            "week": {"from": monday, "days": {d.isoformat(): m for d, m in times}, "total": sum(m for _, m in times)}}


def search(db: Session, user: User, q: str, limit: int = 20) -> list[dict]:
    """Projects, issues (by key or words), comments, updates and Claude sessions with every word of q."""
    vis = visible_ids(user)
    m = KEY_RE.match(q or "")
    out = []
    if m:
        try:
            it = find_issue(db, user, q)
            out.append({"type": "issue", "id": it.id, "project_id": it.project_id, "title": f"{m[1].upper()}-{it.number} {it.title}", "text": LABEL[it.status]})
        except HTTPException:
            pass
    terms = [t for t in re.findall(r"\w+", (q or "").lower()) if len(t) > 1][:8]
    if not terms:
        return out

    def all_terms(*cols):
        hay = func.lower(func.concat_ws(" ", *cols))
        return and_(*(hay.contains(t) for t in terms))
    keys = dict(db.execute(select(WorkProject.id, WorkProject.key).where(WorkProject.id.in_(vis))).all())
    for p in db.scalars(select(WorkProject).where(WorkProject.id.in_(vis), all_terms(WorkProject.name, WorkProject.key, WorkProject.description,
                                                                                    WorkProject.summary, WorkProject.left_off)).limit(limit)):
        out.append({"type": "project", "id": p.id, "project_id": p.id, "title": f"{p.key} · {p.name}", "text": (p.summary or p.description or p.left_off)[:300]})
    for i in db.scalars(select(WorkIssue).where(WorkIssue.project_id.in_(vis), all_terms(WorkIssue.title, WorkIssue.description))
                        .order_by(WorkIssue.updated_at.desc()).limit(limit)):
        out.append({"type": "issue", "id": i.id, "project_id": i.project_id, "title": f"{keys[i.project_id]}-{i.number} {i.title}",
                    "text": f"{LABEL[i.status]} · {i.description[:240]}"})
    for c in db.scalars(select(WorkComment).join(WorkIssue, WorkIssue.id == WorkComment.issue_id).where(WorkIssue.project_id.in_(vis), all_terms(WorkComment.text))
                        .order_by(WorkComment.created_at.desc()).limit(limit)):
        i = db.get(WorkIssue, c.issue_id)
        out.append({"type": "comment", "id": c.id, "issue_id": i.id, "project_id": i.project_id, "title": f"Comment on {keys[i.project_id]}-{i.number}", "text": c.text[:300]})
    for u in db.scalars(select(WorkUpdate).where(WorkUpdate.project_id.in_(vis), all_terms(WorkUpdate.text)).order_by(WorkUpdate.created_at.desc()).limit(limit)):
        out.append({"type": "update", "id": u.id, "project_id": u.project_id, "title": f"{keys[u.project_id]} · {u.kind}, {u.created_at:%b %-d}", "text": u.text[:300]})
    for s in db.scalars(select(OrbitSession).where(OrbitSession.user_id == user.id, all_terms(OrbitSession.title, OrbitSession.summary, OrbitSession.text))
                        .order_by(OrbitSession.created_at.desc()).limit(limit)):
        out.append({"type": "session", "id": s.id, "project_id": s.project_id, "title": s.title or "Claude session", "text": (s.summary or "")[:300]})
    return out[: limit * 2]


def memory(db: Session, user: User, project_id: int | None = None, team: bool = True) -> str:
    """This person's work as a Markdown brief for Claude: paste into a project's instructions, memory or a CLAUDE.md."""
    names = user_names(db)
    if project_id:
        ps = [get_project(db, user, project_id)]
    else:
        ps = sorted(db.scalars(select(WorkProject).where(WorkProject.id.in_(visible_ids(user)), WorkProject.status.in_(("active", "paused")))),
                    key=lambda p: (p.owner_id != user.id, -p.last_activity_at.timestamp()))
    lines = [f"# Work context for {user.name}", f"_From Orbit / Worklog, {now():%B %-d, %Y}. Projects, where each was left off, and what is open._", ""]
    for p in ps:
        if not team and not project_id and p.owner_id != user.id:
            continue
        lead = "" if p.owner_id == user.id else f" (lead: {names.get(p.owner_id, '')})"
        lines += [f"## {p.key} · {p.name}{lead}", f"Status: {p.status}. Last activity: {p.last_activity_at:%b %-d}."]
        if p.summary or p.description:
            lines += ["", p.summary or p.description]
        if p.left_off:
            lines += ["", f"**Where it was left off:** {p.left_off}"]
        if p.next_steps:
            lines += ["", "**Next steps:**", *[f"- {s}" for s in p.next_steps]]
        sprint = db.scalar(select(WorkSprint).where(WorkSprint.project_id == p.id, WorkSprint.state == "active"))
        if sprint:
            lines += ["", f"**Active sprint:** {sprint.name}" + (f", ends {sprint.end_date:%b %-d}" if sprint.end_date else "") + (f". Goal: {sprint.goal}" if sprint.goal else "")]
        items = db.scalars(select(WorkIssue).where(WorkIssue.project_id == p.id, WorkIssue.status.in_(OPEN))
                           .order_by(WorkIssue.priority.desc(), WorkIssue.rank).limit(30)).all()
        if items:
            lines += ["", "**Open issues:**"]
            for i in items:
                extra = "".join([f", due {i.due:%b %-d}" if i.due else "", f", {names.get(i.assignee_id)}" if i.assignee_id else ", unassigned"])
                lines.append(f"- {p.key}-{i.number} [{LABEL[i.status]}] {i.title} ({i.type}, {PRIORITIES[i.priority].lower()}{extra})")
        dec = db.scalars(select(WorkUpdate).where(WorkUpdate.project_id == p.id, WorkUpdate.kind == "decision").order_by(WorkUpdate.created_at.desc()).limit(5)).all()
        if dec:
            lines += ["", "**Recent decisions:**", *[f"- {d.created_at:%b %-d}: {d.text}" for d in dec]]
        recent = db.scalars(select(WorkUpdate).where(WorkUpdate.project_id == p.id, WorkUpdate.kind != "decision").order_by(WorkUpdate.created_at.desc()).limit(5)).all()
        if recent:
            lines += ["", "**Latest updates:**", *[f"- {u.created_at:%b %-d}: {u.text[:300]}" for u in recent]]
        lines.append("")
    if len(lines) <= 3:
        lines.append("Nothing recorded yet.")
    return "\n".join(lines).strip() + "\n"


def folder_for(db: Session, user: User, path: str) -> OrbitFolder:
    f = db.scalar(select(OrbitFolder).where(OrbitFolder.user_id == user.id, OrbitFolder.path == path))
    if f is None:
        f = OrbitFolder(user_id=user.id, path=path)
        db.add(f)
        db.flush()
    f.last_seen_at = now()
    return f
