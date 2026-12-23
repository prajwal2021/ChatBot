"""What Claude (and any assistant) can do with Worklog and Orbit: one set of tools for the Claude connector (MCP) and
Orbit's own chat. "What am I working on?", "create a task for Ryan", "move KBC-12 to review", "log 2h on KBC-12",
"where did I leave off?" all land here.

Each tool takes (db, ctx, args) and returns text for the model. Changes go through work_core with the caller's Ctx,
so they show in history and can be undone like any other.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Callable

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import work_core as core
from .models import User
from .work_models import ISSUE_TYPES, OPEN, PRIORITIES, ROLES, STATUS_IDS, WorkComment, WorkIssue, WorkProject, WorkSprint, WorkTime, WorkUpdate


@dataclass
class Tool:
    name: str
    description: str
    params: dict
    required: list[str]
    run: Callable[[Session, core.Ctx, dict], str]
    writes: bool = False

    def schema(self) -> dict:
        return {"name": self.name, "description": self.description,
                "inputSchema": {"type": "object", "properties": self.params, "required": self.required, "additionalProperties": False}}


PROJECT = {"type": "string", "description": "A project's key (like KBC), name, or id."}
ISSUE = {"type": "string", "description": "An issue key, like KBC-12."}
PERSON = {"type": "string", "description": "A person's name, or 'me'."}
STATUS = {"type": "string", "enum": list(STATUS_IDS), "description": "todo, doing (in progress), review, blocked, done, dropped (won't do)"}
PRIORITY = {"type": "string", "enum": list(PRIORITIES)}


def _when(d) -> str:
    return d.strftime("%b %-d") if d else ""


def _project(db, ctx, ref, need="view") -> WorkProject:
    p = core.find_project(db, ctx.user, ref, need)
    if p is None:
        raise HTTPException(404, f"No project matches “{ref}”. orbit_overview lists them.")
    return p


def _person(db, ctx, ref) -> User:
    if str(ref).strip().lower() in ("me", "myself", "i"):
        return ctx.user
    u = core.find_user(db, ref)
    if u is None:
        raise HTTPException(404, f"Nobody called “{ref}” (or more than one match: use the full name).")
    return u


def _sprint(db, p: WorkProject, ref) -> int | None:
    if ref in (None, ""):
        return None
    s = str(ref).strip().lower()
    if s in ("backlog", "none"):
        return None
    q = select(WorkSprint).where(WorkSprint.project_id == p.id, WorkSprint.state != "closed")
    rows = db.scalars(q).all()
    if s in ("active", "current"):
        hit = next((x for x in rows if x.state == "active"), None)
    elif s in ("next", "future"):
        hit = next((x for x in sorted(rows, key=lambda x: x.id) if x.state == "future"), None)
    else:
        hit = next((x for x in rows if str(x.id) == s or x.name.lower() == s or s in x.name.lower()), None)
    if hit is None:
        raise HTTPException(404, f"No open sprint “{ref}” in {p.key}.")
    return hit.id


def _line(it: WorkIssue, key: str, names: dict) -> str:
    bits = [it.type, PRIORITIES[it.priority].lower(), names.get(it.assignee_id) or "unassigned",
            f"{it.points:g} pts" if it.points else "", f"due {_when(it.due)}" if it.due else ""]
    return f"- {key}-{it.number} [{core.LABEL[it.status]}] {it.title} ({', '.join(b for b in bits if b)})"


def _project_text(db: Session, user: User, p: WorkProject, names: dict, full: bool = False) -> str:
    c = core.counts(db, [p.id])[p.id]
    lead = "" if p.owner_id == user.id else f", lead {names.get(p.owner_id, '')}"
    out = [f"### {p.key} · {p.name}{lead}", f"Status {p.status}; last activity {_when(p.last_activity_at)}; issues: {c['doing']} in progress, "
           f"{c['review']} in review, {c['todo']} to do, {c['blocked']} blocked, {c['done']} done."]
    if p.summary or p.description:
        out.append(p.summary or p.description)
    if p.left_off:
        out.append(f"Left off: {p.left_off}")
    if p.next_steps:
        out.append("Next: " + "; ".join(p.next_steps))
    s = db.scalar(select(WorkSprint).where(WorkSprint.project_id == p.id, WorkSprint.state == "active"))
    if s:
        out.append(f"Active sprint: {s.name}" + (f" (ends {_when(s.end_date)})" if s.end_date else "") + (f", goal: {s.goal}" if s.goal else ""))
    items = db.scalars(select(WorkIssue).where(WorkIssue.project_id == p.id, WorkIssue.status.in_(OPEN))
                       .order_by(WorkIssue.priority.desc(), WorkIssue.rank).limit(60 if full else 15)).all()
    out += [_line(i, p.key, names) for i in items]
    if full:
        mem = core.members(db, p)
        out.append("People: " + ", ".join(f"{names.get(u, '')} ({r})" for u, r in mem))
        ups = db.scalars(select(WorkUpdate).where(WorkUpdate.project_id == p.id).order_by(WorkUpdate.created_at.desc()).limit(10)).all()
        if ups:
            out.append("Recent timeline:")
            out += [f"- {_when(u.created_at)} {u.kind} ({names.get(u.user_id, '')}): {u.text[:300]}" for u in ups]
    return "\n".join(out)


# ── reading ───────────────────────────────────────────────────────────────────

def t_my_work(db, ctx, a):
    who = _person(db, ctx, a.get("person") or "me")
    names = core.user_names(db)
    vis = core.visible_ids(ctx.user)
    items = db.scalars(select(WorkIssue).where(WorkIssue.project_id.in_(vis), WorkIssue.assignee_id == who.id, WorkIssue.status.in_(OPEN))
                       .order_by(WorkIssue.status, WorkIssue.priority.desc(), WorkIssue.rank)).all()
    keys = core.keys_of(db, {i.project_id for i in items})
    me = who.id == ctx.user.id
    head = f"{'Your' if me else who.name + chr(39) + 's'} open issues ({len(items)})" + ("" if me else " in projects you share")
    lines = [head + ":"] + [_line(i, keys[i.project_id], names) for i in items] if items else [f"{'You have' if me else who.name + ' has'} no open issues."]
    if me:
        ov = core.overview(db, ctx.user)
        if ov["left_off"]:
            lines.append("\nWhere you left off:")
            lines += [f"- {x['key']} {x['name']}: {x['left_off'] or '(not noted)'}" for x in ov["left_off"][:4]]
        if ov["suggestions"]:
            lines.append("\nStart here:")
            lines += [f"- {s['key']} {s['title']}: {s['reason']}" for s in ov["suggestions"][:5]]
    return "\n".join(lines)


def t_overview(db, ctx, a):
    names = core.user_names(db)
    q = select(WorkProject).where(WorkProject.id.in_(core.visible_ids(ctx.user)), WorkProject.status.in_(("active", "paused")))
    if a.get("person"):
        who = _person(db, ctx, a["person"])
        q = q.where(or_(WorkProject.owner_id == who.id, WorkProject.id.in_(select(WorkIssue.project_id).where(WorkIssue.assignee_id == who.id))))
    ps = sorted(db.scalars(q), key=lambda p: (p.owner_id != ctx.user.id, -p.last_activity_at.timestamp()))
    if not ps:
        return "No projects yet. Create one (orbit_create_project) or log work (orbit_log_work)."
    return "\n\n".join(_project_text(db, ctx.user, p, names) for p in ps[:15])


def t_left_off(db, ctx, a):
    names = core.user_names(db)
    if a.get("project"):
        return _project_text(db, ctx.user, _project(db, ctx, a["project"]), names)
    ps = db.scalars(select(WorkProject).where(WorkProject.id.in_(core.visible_ids(ctx.user)), WorkProject.status == "active")
                    .order_by(WorkProject.last_activity_at.desc()).limit(5)).all()
    if not ps:
        return "Nothing recorded yet."
    return "\n\n".join(f"### {p.key} · {p.name}, last touched {_when(p.last_activity_at)}\nLeft off: {p.left_off or '(not noted)'}"
                       + ("\nNext: " + "; ".join(p.next_steps) if p.next_steps else "") for p in ps)


def t_get_project(db, ctx, a):
    return _project_text(db, ctx.user, _project(db, ctx, a["project"]), core.user_names(db), full=True)


def t_get_issue(db, ctx, a):
    it = core.find_issue(db, ctx.user, a["issue"])
    p = db.get(WorkProject, it.project_id)
    names = core.user_names(db)
    out = [f"{p.key}-{it.number}: {it.title}", f"{it.type}, {core.LABEL[it.status]}, {PRIORITIES[it.priority]} priority, "
           f"assignee {names.get(it.assignee_id) or 'none'}, reporter {names.get(it.reporter_id) or '?'}"
           + (f", {it.points:g} points" if it.points else "") + (f", due {_when(it.due)}" if it.due else "") + (f", labels {', '.join(it.labels)}" if it.labels else "")]
    if it.sprint_id:
        out.append(f"Sprint: {db.get(WorkSprint, it.sprint_id).name}")
    for k, lab in (("epic_id", "Epic"), ("parent_id", "Parent")):
        if getattr(it, k):
            o = db.get(WorkIssue, getattr(it, k))
            out.append(f"{lab}: {p.key}-{o.number} {o.title}")
    if it.depends_on:
        deps = db.scalars(select(WorkIssue).where(WorkIssue.id.in_(it.depends_on))).all()
        keys = core.keys_of(db, {d.project_id for d in deps})
        out.append("Blocked by: " + ", ".join(f"{keys[d.project_id]}-{d.number} ({core.LABEL[d.status]})" for d in deps))
    if it.description:
        out += ["", it.description[:4000]]
    subs = db.scalars(select(WorkIssue).where(WorkIssue.parent_id == it.id)).all()
    if subs:
        out += ["", "Subtasks:"] + [_line(s, p.key, names) for s in subs]
    cs = db.scalars(select(WorkComment).where(WorkComment.issue_id == it.id).order_by(WorkComment.created_at.desc()).limit(10)).all()
    if cs:
        out += ["", "Latest comments:"] + [f"- {_when(c.created_at)} {names.get(c.user_id, '')}: {c.text[:500]}" for c in reversed(cs)]
    spent = sum(t.minutes for t in db.scalars(select(WorkTime).where(WorkTime.issue_id == it.id)))
    if spent:
        out.append(f"Time logged: {spent // 60}h {spent % 60}m")
    return "\n".join(out)


def t_find(db, ctx, a):
    names = core.user_names(db)
    q = select(WorkIssue).where(WorkIssue.project_id.in_(core.visible_ids(ctx.user)))
    if a.get("project"):
        p = _project(db, ctx, a["project"])
        q = q.where(WorkIssue.project_id == p.id)
        if a.get("sprint"):
            q = q.where(WorkIssue.sprint_id == _sprint(db, p, a["sprint"]))
    if a.get("assignee"):
        if str(a["assignee"]).lower() in ("none", "unassigned", "nobody"):
            q = q.where(WorkIssue.assignee_id.is_(None))
        else:
            q = q.where(WorkIssue.assignee_id == _person(db, ctx, a["assignee"]).id)
    st = a.get("status")
    if st == "open" or not st:
        q = q.where(WorkIssue.status.in_(OPEN))
    elif st != "any":
        q = q.where(WorkIssue.status == st)
    if a.get("type"):
        q = q.where(WorkIssue.type == a["type"])
    if a.get("label"):
        q = q.where(WorkIssue.labels.contains([str(a["label"]).lower()]))
    if a.get("text"):
        for t in str(a["text"]).lower().split()[:6]:
            q = q.where(or_(WorkIssue.title.ilike(f"%{t}%"), WorkIssue.description.ilike(f"%{t}%")))
    rows = db.scalars(q.order_by(WorkIssue.priority.desc(), WorkIssue.updated_at.desc()).limit(50)).all()
    keys = core.keys_of(db, {i.project_id for i in rows})
    return "\n".join(_line(i, keys[i.project_id], names) for i in rows) or "No issues match."


def t_search(db, ctx, a):
    hits = core.search(db, ctx.user, a["query"])
    return "\n".join(f"- {h['type']}: {h['title']} — {h['text']}" for h in hits) or "Nothing found."


def t_sprint(db, ctx, a):
    p = _project(db, ctx, a["project"])
    names = core.user_names(db)
    s = db.scalar(select(WorkSprint).where(WorkSprint.project_id == p.id, WorkSprint.state == "active"))
    if not s:
        fut = db.scalars(select(WorkSprint).where(WorkSprint.project_id == p.id, WorkSprint.state == "future")).all()
        return f"{p.key} has no active sprint." + (f" Planned: {', '.join(x.name for x in fut)}." if fut else "")
    st = core.sprint_dict(db, s)["stats"]
    items = db.scalars(select(WorkIssue).where(WorkIssue.sprint_id == s.id).order_by(WorkIssue.status, WorkIssue.rank)).all()
    head = (f"{s.name} ({_when(s.start_date)}–{_when(s.end_date)})" + (f". Goal: {s.goal}" if s.goal else "")
            + f"\n{st['done']}/{st['issues']} issues done, {st['done_points']:g}/{st['points']:g} points.")
    return head + "\n" + "\n".join(_line(i, p.key, names) for i in items)


def t_suggest(db, ctx, a):
    ov = core.overview(db, ctx.user)
    lines = [f"- {s['key']} {s['title']} ({s['project']}): {s['reason']}" for s in ov["suggestions"]]
    if ov["waiting_on_others"]:
        lines.append("Waiting on others:")
        lines += [f"- {w['key']} {w['title']} waits for {w['waits_for_key']} “{w['waits_for']}” ({w['owner']})" for w in ov["waiting_on_others"]]
    return "\n".join(lines) or "Nothing stands out: no blocked, overdue, urgent, stale or in-review issues."


def t_team(db, ctx, a):
    if a.get("person"):
        return t_my_work(db, ctx, {"person": a["person"]})
    names = core.user_names(db)
    vis = core.visible_ids(ctx.user)
    rows = db.scalars(select(WorkIssue).where(WorkIssue.project_id.in_(vis), WorkIssue.status.in_(("doing", "review", "blocked")),
                                              WorkIssue.assignee_id.is_not(None)).order_by(WorkIssue.assignee_id, WorkIssue.updated_at.desc())).all()
    from . import work_team
    org = work_team.org_text(db)
    if not rows:
        return (org + "\n\n" if org else "") + "Nobody has anything in progress in the projects you share."
    keys = core.keys_of(db, {i.project_id for i in rows})
    by: dict[int, list[str]] = {}
    for i in rows:
        by.setdefault(i.assignee_id, []).append(_line(i, keys[i.project_id], names))
    return (org + "\n\n" if org else "") + "\n\n".join(f"## {names.get(u, '')}\n" + "\n".join(ls[:12]) for u, ls in by.items())


def t_memory(db, ctx, a):
    p = _project(db, ctx, a["project"]) if a.get("project") else None
    return core.memory(db, ctx.user, p.id if p else None)


# ── writing ───────────────────────────────────────────────────────────────────

def t_log(db, ctx, a):
    from . import orbit_ai
    hint = _project(db, ctx, a["project"], "edit") if a.get("project") else None
    return orbit_ai.log_text(db, ctx, a["text"], hint)["said"]


def _issue_fields(db, ctx, p: WorkProject, a: dict) -> dict:
    f = {}
    for k in ("type", "description", "labels", "points", "due", "status"):
        if a.get(k) not in (None, ""):
            f[k] = a[k]
    if a.get("priority") not in (None, ""):
        f["priority"] = a["priority"]
    if a.get("assignee") not in (None, ""):
        f["assignee_id"] = None if str(a["assignee"]).lower() in ("none", "nobody", "unassigned") else _person(db, ctx, a["assignee"]).id
    if a.get("sprint") not in (None, ""):
        f["sprint_id"] = _sprint(db, p, a["sprint"])
    for k, fk in (("epic", "epic_id"), ("parent", "parent_id")):
        if a.get(k):
            o = core.find_issue(db, ctx.user, a[k])
            f[fk] = o.id
    return f


def t_create_issue(db, ctx, a):
    p = _project(db, ctx, a["project"], "edit")
    f = _issue_fields(db, ctx, p, a)
    it = core.create_issue(db, ctx, p, a["title"], **f)
    names = core.user_names(db)
    return f"Created {p.key}-{it.number} “{it.title}” ({it.type}, {core.LABEL[it.status]}" + (f", assigned to {names.get(it.assignee_id)}" if it.assignee_id else "") + ")."


def t_update_issue(db, ctx, a):
    it = core.find_issue(db, ctx.user, a["issue"], "edit")
    p = db.get(WorkProject, it.project_id)
    f = _issue_fields(db, ctx, p, a)
    if a.get("title"):
        f["title"] = a["title"]
    if "assignee" in a and a["assignee"] is None:
        f["assignee_id"] = None
    changed = core.edit_issue(db, ctx, it, **f) if f else False
    if a.get("note"):
        core.add_comment(db, ctx, it, a["note"])
    names = core.user_names(db)
    state = f"{p.key}-{it.number} “{it.title}” is {core.LABEL[it.status]}" + (f", assigned to {names.get(it.assignee_id)}" if it.assignee_id else "")
    return (state + ".") if changed or a.get("note") else f"Nothing to change: {state}."


def t_comment(db, ctx, a):
    it = core.find_issue(db, ctx.user, a["issue"], "edit")
    core.add_comment(db, ctx, it, a["text"])
    return f"Commented on {db.get(WorkProject, it.project_id).key}-{it.number}."


def t_log_time(db, ctx, a):
    it = core.find_issue(db, ctx.user, a["issue"], "edit")
    m = core.parse_duration(a["duration"])
    day = date.fromisoformat(a["day"][:10]) if a.get("day") else None
    core.log_time(db, ctx, it, m, day, a.get("note") or "")
    return f"Logged {m // 60}h {m % 60}m on {db.get(WorkProject, it.project_id).key}-{it.number}."


def t_create_project(db, ctx, a):
    p = core.create_project(db, ctx, a["name"], a.get("key"), a.get("description") or "", a.get("board") or "scrum")
    for name in a.get("members") or []:
        core.set_member(db, ctx, p, _person(db, ctx, name).id, "editor")
    return f"Created project {p.key} · {p.name}. Issues will be {p.key}-1, {p.key}-2 …"


def t_add_member(db, ctx, a):
    p = _project(db, ctx, a["project"], "admin")
    u = _person(db, ctx, a["person"])
    r = a.get("role") or "editor"
    core.set_member(db, ctx, p, u.id, None if r == "remove" else r)
    return f"{u.name} is {'no longer in' if r == 'remove' else 'now ' + r + ' in'} {p.key}."


def t_left_off_set(db, ctx, a):
    p = _project(db, ctx, a["project"], "edit")
    core.edit_project(db, ctx, p, left_off=a["left_off"], next_steps=a.get("next_steps"))
    return f"Noted where {p.key} was left off."


def t_sprint_admin(db, ctx, a):
    p = _project(db, ctx, a["project"], "admin")
    act = a["action"]
    if act == "create":
        s = core.create_sprint(db, ctx, p, a.get("name") or "", a.get("goal") or "",
                               date.fromisoformat(a["start"]) if a.get("start") else None, date.fromisoformat(a["end"]) if a.get("end") else None)
        return f"Created {s.name}."
    if act == "start":
        sid = _sprint(db, p, a.get("sprint") or "next")
        s = db.get(WorkSprint, sid)
        core.start_sprint(db, ctx, s, date.fromisoformat(a["start"]) if a.get("start") else None, date.fromisoformat(a["end"]) if a.get("end") else None)
        return f"Started {s.name}: {_when(s.start_date)}–{_when(s.end_date)}."
    if act == "complete":
        s = db.get(WorkSprint, _sprint(db, p, "active"))
        to = _sprint(db, p, a["move_to"]) if a.get("move_to") else None
        r = core.complete_sprint(db, ctx, s, to)
        return f"Completed {s.name}: {r['done']}/{r['issues']} issues done; {r['moved']} moved to {'the next sprint' if to else 'the backlog'}."
    return "action is create, start or complete."


def t_kb_search(db, ctx, a):
    from . import everything
    return everything.as_text(everything.search(db, ctx.user, a["query"], kinds={"articles", "topics", "visitors"}))


def t_kb_read(db, ctx, a):
    from . import everything
    return everything.read_article(db, ctx.user, a["article"])


TOOLS: list[Tool] = [
    Tool("kb_search", "Search the knowledge bases in KB Curation: articles (the text the chatbots answer from), Signal topics (questions the "
         "assistants couldn't answer) and visitor comments and requests. Use for 'what does the KB say about …', 'is there an article on …', "
         "'what are people asking that we can't answer'.", {"query": {"type": "string"}}, ["query"], t_kb_search),
    Tool("kb_read_article", "Read one knowledge base article in full, by its article id (from kb_search) or KB number (e.g. KB0031445).",
         {"article": {"type": "string", "description": "Article id or KB number"}}, ["article"], t_kb_read),
    Tool("orbit_my_work", "What am I (or a teammate) working on: open issues assigned to them, and for me also where I left off and what to "
         "start with. Use for 'what am I working on', 'my to-do list', 'what's on Ryan's plate'.", {"person": PERSON}, [], t_my_work),
    Tool("orbit_overview", "All projects you're in (or a teammate's), each with status, where it was left off, next steps, active sprint and open issues.",
         {"person": PERSON}, [], t_overview),
    Tool("orbit_where_left_off", "Where work was left off and the next steps, for one project or the most recent ones. Use at the start of a session.",
         {"project": PROJECT}, [], t_left_off),
    Tool("orbit_get_project", "Everything about one project: summary, left off, next steps, active sprint, open issues, people, timeline.",
         {"project": PROJECT}, ["project"], t_get_project),
    Tool("orbit_get_issue", "One issue in full: details, status, people, sprint, epic, blockers, description, subtasks, comments, time.",
         {"issue": ISSUE}, ["issue"], t_get_issue),
    Tool("orbit_find_issues", "List issues by project, sprint, assignee, status, type, label or words.",
         {"project": PROJECT, "sprint": {"type": "string", "description": "active, next, or a sprint name (needs project)"},
          "assignee": {"type": "string", "description": "a name, 'me', or 'unassigned'"},
          "status": {"type": "string", "description": "open (default), any, or a status id"}, "type": {"type": "string", "enum": list(ISSUE_TYPES)},
          "label": {"type": "string"}, "text": {"type": "string"}}, [], t_find),
    Tool("orbit_search", "Search projects, issues, comments, updates and past Claude sessions by words or an issue key.",
         {"query": {"type": "string"}}, ["query"], t_search),
    Tool("orbit_sprint", "The active sprint of a project: dates, goal, progress and its issues.", {"project": PROJECT}, ["project"], t_sprint),
    Tool("orbit_suggest_next", "What to work on next: blocked, overdue, due soon, in review, stale or urgent issues, and what others wait on.", {}, [], t_suggest),
    Tool("orbit_team", "The team (who does what and who reports to whom) and what teammates have in progress, in review or blocked, in the projects "
         "you share; or one person's open issues. Use it to decide who a task goes to and who reviews it.",
         {"person": PERSON}, [], t_team),
    Tool("orbit_memory", "A Markdown brief of your work (or one project) to keep as context or memory.", {"project": PROJECT}, [], t_memory),
    Tool("orbit_log_work", "Record what was done, decided, found or planned, in plain words. Orbit files it in the right project: updates or "
         "creates issues, adds to the timeline, and notes where it was left off and next steps. Use when the person says what they worked on, "
         "at the end of a piece of work, or when asked to update Orbit/Worklog.",
         {"text": {"type": "string", "description": "What happened, with enough detail to be useful later."}, "project": PROJECT}, ["text"], t_log, True),
    Tool("orbit_create_issue", "Create an issue (task, bug, story, epic, subtask …), optionally assigned to someone ('create a task for Ryan'). "
         "Assigning someone who isn't in the project adds them as an editor.",
         {"project": PROJECT, "title": {"type": "string"}, "type": {"type": "string", "enum": list(ISSUE_TYPES)}, "assignee": PERSON,
          "priority": PRIORITY, "description": {"type": "string"}, "due": {"type": "string", "description": "YYYY-MM-DD"},
          "points": {"type": "number"}, "labels": {"type": "array", "items": {"type": "string"}}, "status": STATUS,
          "sprint": {"type": "string", "description": "active, next, a sprint name, or backlog"}, "epic": ISSUE,
          "parent": {"type": "string", "description": "Parent issue key, for a subtask"}}, ["project", "title"], t_create_issue, True),
    Tool("orbit_update_issue", "Change an issue: status (e.g. move to review/done), assignee, priority, title, description, due, points, labels, "
         "sprint, epic; 'note' adds a comment.",
         {"issue": ISSUE, "status": STATUS, "assignee": PERSON, "priority": PRIORITY, "title": {"type": "string"}, "description": {"type": "string"},
          "due": {"type": "string"}, "points": {"type": "number"}, "labels": {"type": "array", "items": {"type": "string"}},
          "sprint": {"type": "string"}, "epic": ISSUE, "type": {"type": "string", "enum": list(ISSUE_TYPES)},
          "note": {"type": "string", "description": "A comment to add"}}, ["issue"], t_update_issue, True),
    Tool("orbit_comment", "Comment on an issue.", {"issue": ISSUE, "text": {"type": "string"}}, ["issue", "text"], t_comment, True),
    Tool("orbit_log_time", "Log time spent on an issue (the work log), e.g. '1h 30m'.",
         {"issue": ISSUE, "duration": {"type": "string"}, "note": {"type": "string"}, "day": {"type": "string", "description": "YYYY-MM-DD, default today"}},
         ["issue", "duration"], t_log_time, True),
    Tool("orbit_create_project", "Create a project (it gets a key like KBC; issues are KBC-1 …), optionally with members.",
         {"name": {"type": "string"}, "key": {"type": "string"}, "description": {"type": "string"}, "board": {"type": "string", "enum": ["scrum", "kanban"]},
          "members": {"type": "array", "items": {"type": "string"}}}, ["name"], t_create_project, True),
    Tool("orbit_add_member", "Add someone to a project (viewer, editor or admin), change their role, or remove them (role 'remove').",
         {"project": PROJECT, "person": PERSON, "role": {"type": "string", "enum": [*ROLES, "remove"]}}, ["project", "person"], t_add_member, True),
    Tool("orbit_set_left_off", "Note where a project was left off and the next steps.",
         {"project": PROJECT, "left_off": {"type": "string"}, "next_steps": {"type": "array", "items": {"type": "string"}}},
         ["project", "left_off"], t_left_off_set, True),
    Tool("orbit_sprint_admin", "Create, start or complete a sprint. Completing moves unfinished issues to 'move_to' (a sprint) or the backlog.",
         {"project": PROJECT, "action": {"type": "string", "enum": ["create", "start", "complete"]}, "sprint": {"type": "string"},
          "name": {"type": "string"}, "goal": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"},
          "move_to": {"type": "string"}}, ["project", "action"], t_sprint_admin, True),
]
BY_NAME = {t.name: t for t in TOOLS}


def call(db: Session, ctx: core.Ctx, name: str, args: dict, table: dict | None = None) -> tuple[str, bool]:
    """Run a tool (from `table`, by default Orbit's). Returns (text, is_error). Commits what it changed; rolls back on a refusal."""
    t = (table if table is not None else BY_NAME).get(name)
    if t is None:
        return f"Unknown tool {name}.", True
    args = args or {}
    missing = [r for r in t.required if args.get(r) in (None, "")]
    if missing:
        return f"{name} needs: {', '.join(missing)}.", True
    try:
        out = t.run(db, ctx, args)
        db.commit()
        return out, False
    except HTTPException as e:
        db.rollback()
        return str(e.detail), True
    except (ValueError, TypeError) as e:
        db.rollback()
        return f"That didn't work: {e}", True
