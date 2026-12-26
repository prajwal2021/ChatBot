"""Atlas in Claude: the connector's tools for a person's memory map (orbit_connect serves them next to Orbit's and
Personal KB's), and what the Claude Code hook gets and gives.

In: atlas_save keeps the conversation Claude is in (its turns, word for word), and the Claude Code sync hook sends every
session by itself once the person turns that on. Out: atlas_recall gives Claude what is remembered about a subject
before it answers, atlas_map the whole map, atlas_thread one conversation to carry on with.

Changes: atlas_item, atlas_set_thread, atlas_set_project and atlas_link do what the person can do on the map by hand
(close a task, reword a decision, rename or move a conversation, rename or merge a project, connect two conversations).
Nothing here deletes a conversation or a project: that stays on the map. The Personal KB chat uses the same tools
(assistant.py), all but atlas_save.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer

from . import atlas, work_core as core
from .atlas_models import (ITEM_KINDS, ITEM_STATUS, LINK_KINDS, PROJECT_STATUS, THREAD_STATES, AtlasItem, AtlasLink, AtlasProject, AtlasSetting,
                           AtlasThread)
from .models import User, now
from .work_tools import Tool

READ_CHARS = 12000
LINK_WORDS = {"continues": "continues", "related": "is related to", "depends_on": "depends on", "supersedes": "supersedes", "duplicates": "duplicates"}


_when = atlas.on


def _thread(db: Session, user: User, ref) -> AtlasThread:
    ref = str(ref or "").strip()
    q = select(AtlasThread).where(AtlasThread.user_id == user.id)
    t = db.scalar(q.where(AtlasThread.id == int(ref))) if ref.isdigit() else (
        db.scalar(q.where(func.lower(AtlasThread.title) == ref.lower())) or db.scalar(q.where(AtlasThread.title.ilike(f"%{ref}%")).order_by(AtlasThread.last_at.desc())))
    if t is None:
        raise HTTPException(404, f"No conversation in your Atlas matches “{ref}”. atlas_map lists them.")
    return t


def _project(db: Session, user: User, ref) -> AtlasProject:
    ref = str(ref or "").strip()
    q = select(AtlasProject).where(AtlasProject.user_id == user.id)
    p = db.scalar(q.where(AtlasProject.id == int(ref))) if ref.isdigit() else (
        db.scalar(q.where(func.lower(AtlasProject.name) == ref.lower())) or db.scalar(q.where(AtlasProject.name.ilike(f"%{ref}%")).order_by(AtlasProject.last_activity_at.desc())))
    if p is None:
        raise HTTPException(404, f"No project in your Atlas matches “{ref}”. atlas_map lists them.")
    return p


def project_brief(db: Session, p: AtlasProject, items: int = 8) -> str:
    """One project as Claude should know it before working on it."""
    out = [f"## {p.name} ({p.status})", p.summary or "(no summary yet)"]
    if p.left_off:
        out.append(f"Left off: {p.left_off}")
    if p.next_steps:
        out.append("Next: " + "; ".join(p.next_steps))
    q = (select(AtlasItem, AtlasThread.title, AtlasThread.id).join(AtlasThread, AtlasThread.id == AtlasItem.thread_id)
         .where(AtlasThread.project_id == p.id).order_by(AtlasItem.id.desc()))
    for label, kind, status in (("Decisions that stand", "decision", "active"), ("Open tasks", "task", "open"), ("Open questions", "question", "open")):
        rows = db.execute(q.where(AtlasItem.kind == kind, AtlasItem.status == status).limit(items)).all()
        if rows:
            out.append(f"{label}:\n" + "\n".join(f"- {i.text} (item {i.id}, thread {tid}, “{title}”)" for i, title, tid in rows))
    return "\n".join(out)


def t_recall(db: Session, ctx: core.Ctx, a: dict) -> str:
    user, topic = ctx.user, str(a.get("topic") or "").strip()
    pid = _project(db, user, a["project"]).id if a.get("project") else None
    out: list[str] = []
    if pid:
        out.append(project_brief(db, db.get(AtlasProject, pid)))
    if topic:
        items = atlas.find_items(db, user, topic, pid, 12)
        if items:
            out.append("Remembered about this:\n" + "\n".join(
                f"- [{i.kind}{', ' + i.status if i.status else ''}] {i.text} (item {i.id}, thread {t.id}, “{t.title}”, {_when(t.last_at)})" for i, t in items))
        found = atlas.search(db, user, topic, pid, k=6)
        if found:
            out.append("From the conversations themselves:\n\n" + "\n\n".join(
                f"(thread {p['thread_id']}, “{p['title']}”, {_when(p['when'])})\n{p['text']}" for p in found))
        if not pid:                                           # the projects those belong to, most relevant first
            seen: list[int] = []
            for tid in [t.id for _, t in items] + [p["thread_id"] for p in found]:
                p = db.scalar(select(AtlasThread.project_id).where(AtlasThread.id == tid))
                if p and p not in seen:
                    seen.append(p)
            out[:0] = [project_brief(db, db.get(AtlasProject, p), 5) for p in seen[:2]]
    elif not pid:
        ps = db.scalars(select(AtlasProject).where(AtlasProject.user_id == user.id, AtlasProject.status == "active")
                        .order_by(AtlasProject.last_activity_at.desc()).limit(5)).all()
        out += [project_brief(db, p, 5) for p in ps]
    if not out:
        return ("Nothing is remembered about that yet. Carry on, and keep this conversation with atlas_save so it is "
                "remembered next time.")
    return ("From the person's Atlas (their memory of earlier conversations with Claude). Treat it as what was said and "
            "decided before; newer entries override older ones. atlas_thread opens a conversation in full.\n\n" + "\n\n".join(out))


def t_map(db: Session, ctx: core.Ctx, a: dict) -> str:
    user = ctx.user
    q = select(AtlasProject).where(AtlasProject.user_id == user.id).order_by(AtlasProject.last_activity_at.desc())
    if a.get("project"):
        q = q.where(AtlasProject.id == _project(db, user, a["project"]).id)
    projects = db.scalars(q).all()
    threads = db.scalars(select(AtlasThread).options(defer(AtlasThread.text)).where(AtlasThread.user_id == user.id, AtlasThread.status != "waiting")
                         .order_by(AtlasThread.last_at.desc())).all()
    titles = {t.id: t.title for t in threads}
    links = db.scalars(select(AtlasLink).where(AtlasLink.user_id == user.id)).all()
    out = []
    for p in projects:
        mine = [t for t in threads if t.project_id == p.id]
        out.append(f"## {p.name} (project {p.id}, {p.status}) · {len(mine)} conversations" + (f"\n{p.summary}" if p.summary else "")
                   + (f"\nLeft off: {p.left_off}" if p.left_off else ""))
        for t in mine[:25]:
            rel = [f"{LINK_WORDS[ln.kind]} thread {ln.dst_id}" for ln in links if ln.src_id == t.id and ln.dst_id in titles]
            out.append(f"- thread {t.id} · “{t.title}” · {t.state} · {_when(t.last_at)}" + (f" · {'; '.join(rel)}" if rel else ""))
    loose = [t for t in threads if not t.project_id]
    if loose and not a.get("project"):
        out.append("## Not in a project yet\n" + "\n".join(f"- thread {t.id} · “{t.title}” · {_when(t.last_at)}" for t in loose[:25]))
    return "\n".join(out) or "The Atlas is empty. Keep this conversation with atlas_save to start it."


def t_thread(db: Session, ctx: core.Ctx, a: dict) -> str:
    t = _thread(db, ctx.user, a["thread"])
    p = db.get(AtlasProject, t.project_id) if t.project_id else None
    items = db.scalars(select(AtlasItem).where(AtlasItem.thread_id == t.id).order_by(AtlasItem.id)).all()
    links = db.execute(select(AtlasLink, AtlasThread.title).join(AtlasThread, AtlasThread.id == func.coalesce(
        func.nullif(AtlasLink.dst_id, t.id), AtlasLink.src_id)).where((AtlasLink.src_id == t.id) | (AtlasLink.dst_id == t.id))).all()
    parts = max((len(t.text) + READ_CHARS - 1) // READ_CHARS, 1)
    part = min(max(int(a.get("part") or parts), 1), parts)     # the end of the conversation first: that is where to carry on
    head = [f"# “{t.title}” (thread {t.id}) · {t.state} · {_when(t.started_at or t.created_at)} to {_when(t.last_at)}",
            f"Project: {p.name}" if p else "Not in a project yet.", t.summary or "(not read yet)"]
    if items:
        head.append("Remembered from it:\n" + "\n".join(f"- [{i.kind}{', ' + i.status if i.status else ''}] {i.text} (item {i.id})" for i in items))
    if links:
        head.append("Connected:\n" + "\n".join(
            (f"- it {LINK_WORDS[ln.kind]} thread {ln.dst_id}" if ln.src_id == t.id else f"- thread {ln.src_id} {LINK_WORDS[ln.kind]} it")
            + f" “{title}”: {ln.why}" for ln, title in links))
    text = t.text[(part - 1) * READ_CHARS: part * READ_CHARS]
    head.append(f"The conversation, part {part} of {parts}" + (f" (ask for part {part - 1} for what came before)" if part > 1 else "") + f":\n\n{text}")
    head.append(f"To carry on from here, keep what is said next with atlas_save (thread {t.id}).")
    return "\n\n".join(head)


def text_of(turns: list) -> str:
    out = []
    for x in turns:
        body = str((x or {}).get("text") or "").strip() if isinstance(x, dict) else ""
        if body:
            out.append(("Person: " if str(x.get("role") or "").lower() in ("user", "human", "person") else "Claude: ") + body)
    return "\n\n".join(out)


def t_save(db: Session, ctx: core.Ctx, a: dict) -> str:
    user = ctx.user
    turns = a.get("turns") or []
    if not isinstance(turns, list) or not (text := text_of(turns)):
        raise ValueError("turns must be a list of {role, text} with what was said")
    t = _thread(db, user, a["thread"]) if a.get("thread") else None
    if t is None:                                             # the same chat saved again without its thread number
        probe = text[:200]
        for old in db.scalars(select(AtlasThread).where(AtlasThread.user_id == user.id, AtlasThread.origin == "connector",
                                                        AtlasThread.last_at > now() - timedelta(days=14)).order_by(AtlasThread.last_at.desc()).limit(40)):
            if probe in old.text:
                t = old
                break
    title = str(a.get("title") or "").strip()
    if t is None:
        t, grew = atlas.keep(db, user, "connector", f"c-{uuid.uuid4().hex}", text, title=title, claude_project=str(a.get("claude_project") or ""),
                             started_at=now())
    else:
        t, grew = atlas.keep(db, user, t.origin, t.external_id, text, claude_project=str(a.get("claude_project") or ""))
        if title and not t.titled_by_person and t.origin == "connector":
            t.title = title[:300]
    if a.get("project") and not t.placed_by_person:
        t.project_id = _project(db, user, a["project"]).id
    if not grew:
        return f"Already kept: thread {t.id} (“{t.title}”) has all of that. Nothing new was added."
    t.status = "queued"
    db.commit()
    atlas.queue_thread(t.id)
    return (f"Kept in Atlas as thread {t.id} (“{t.title or 'untitled'}”): {grew:,} new characters, {t.messages} messages in all. It is being read "
            f"for decisions, tasks and links now. Next time in this conversation, save only what was said since, with thread {t.id}.")


# ── changes ───────────────────────────────────────────────────────────────────

def _say(i: AtlasItem) -> str:
    return f"item {i.id} [{i.kind}{', ' + i.status if i.status else ''}] “{i.text}”"


def t_item(db: Session, ctx: core.Ctx, a: dict) -> str:
    """Add, change or remove one remembered item."""
    user = ctx.user
    if a.get("item") in (None, ""):
        kind, text = str(a.get("kind") or "").strip().lower(), str(a.get("text") or "").strip()
        if not a.get("thread") or kind not in ITEM_KINDS or len(text) < 2:
            raise ValueError("To add an item give thread, kind (decision, task, question, highlight or milestone) and text. To change one give its item number.")
        t = _thread(db, user, a["thread"])
        i = AtlasItem(user_id=user.id, thread_id=t.id, kind=kind, text=text[:600], status=ITEM_STATUS[kind][0], by_person=True)
        db.add(i)
        db.commit()
        atlas.queue_brief(t.project_id)
        return f"Added {_say(i)} to thread {t.id} (“{t.title}”)."
    i = db.get(AtlasItem, int(a["item"])) if str(a["item"]).strip().isdigit() else None
    if i is None or i.user_id != user.id:
        raise HTTPException(404, f"There is no item {a['item']} in your Atlas. atlas_recall and atlas_thread give the item numbers.")
    pid = db.scalar(select(AtlasThread.project_id).where(AtlasThread.id == i.thread_id))
    if a.get("remove"):
        was = _say(i)
        db.delete(i)
        db.commit()
        atlas.queue_brief(pid)
        return f"Removed {was}."
    status, text = a.get("status"), str(a.get("text") or "").strip()
    if status is None and not text:
        raise ValueError("Say what to change: status, text, or remove.")
    if status is not None:
        status = str(status).strip().lower()
        if status not in ITEM_STATUS[i.kind] or not status:
            raise ValueError(f"A {i.kind} can be: {', '.join(x for x in ITEM_STATUS[i.kind] if x) or 'nothing else (it has no status)'}.")
        i.status, i.note = status, ""
    if text:
        i.text, i.by_person = text[:600], True
    i.updated_at = now()
    db.commit()
    atlas.queue_brief(pid)
    return f"Changed: {_say(i)}."


def t_set_thread(db: Session, ctx: core.Ctx, a: dict) -> str:
    """Rename a conversation, set its state, or move it to a project."""
    user = ctx.user
    t = _thread(db, user, a["thread"])
    was, done = t.project_id, []
    if (title := str(a.get("title") or "").strip()):
        t.title, t.titled_by_person = title[:300], True
        done.append(f"renamed to “{t.title}”")
    if a.get("state") is not None:
        state = str(a["state"]).strip().lower()
        if state not in THREAD_STATES:
            raise ValueError(f"A conversation can be: {', '.join(THREAD_STATES)}.")
        t.state = state
        done.append(f"marked {state}")
    if a.get("project") is not None:
        ref = str(a["project"]).strip()
        if ref.lower() in ("", "none"):
            t.project_id, t.placed_by_person = None, True
            done.append("taken out of its project")
        else:
            try:
                p = _project(db, user, ref)
            except HTTPException:
                if not a.get("create_project") or ref.isdigit():
                    raise
                p = atlas.new_project(db, user.id, ref, by_person=True)
                db.flush()
            t.project_id, t.placed_by_person = p.id, True
            done.append(f"moved to project “{p.name}” (project {p.id})")
    if not done:
        raise ValueError("Say what to change: title, state or project.")
    t.updated_at = now()
    db.commit()
    if t.project_id != was:
        atlas.queue_brief(was)
        atlas.queue_brief(t.project_id)
    return f"Thread {t.id} (“{t.title}”): {', '.join(done)}."


def t_set_project(db: Session, ctx: core.Ctx, a: dict) -> str:
    """Create a project, rename one, set its status, or merge it into another."""
    user = ctx.user
    if a.get("create"):
        p = atlas.new_project(db, user.id, str(a["create"]), by_person=True)
        db.commit()
        return f"Project “{p.name}” is project {p.id}. Move conversations into it with atlas_set_thread."
    if not a.get("project"):
        raise ValueError("Give project (to change one) or create (a name for a new one).")
    p = _project(db, user, a["project"])
    if a.get("merge_into"):
        into = _project(db, user, a["merge_into"])
        if into.id == p.id:
            raise ValueError("Pick another project to merge into.")
        n = db.scalar(select(func.count()).select_from(AtlasThread).where(AtlasThread.project_id == p.id)) or 0
        for t in db.scalars(select(AtlasThread).options(defer(AtlasThread.text)).where(AtlasThread.project_id == p.id)):
            t.project_id = into.id
        into.aliases = list(dict.fromkeys([*(into.aliases or []), *(p.aliases or []), p.name]))[-30:]
        name = p.name
        db.delete(p)
        db.commit()
        atlas.queue_brief(into.id)
        return f"Merged “{name}” into “{into.name}” (project {into.id}): {n} conversations moved, and “{name}” is gone."
    done = []
    if (name := str(a.get("name") or "").strip()):
        p.name, p.named_by_person = name[:80], True
        done.append(f"renamed to “{p.name}”")
    if a.get("status") is not None:
        status = str(a["status"]).strip().lower()
        if status not in PROJECT_STATUS:
            raise ValueError(f"A project can be: {', '.join(PROJECT_STATUS)}.")
        p.status = status
        done.append(f"marked {status}")
    if not done:
        raise ValueError("Say what to change: name, status or merge_into.")
    p.updated_at = now()
    db.commit()
    return f"Project {p.id} (“{p.name}”): {', '.join(done)}."


def t_link(db: Session, ctx: core.Ctx, a: dict) -> str:
    """Connect two conversations, change how they connect, or disconnect them."""
    user = ctx.user
    src, dst = _thread(db, user, a["thread"]), _thread(db, user, a["other"])
    kind = str(a.get("kind") or "related").strip().lower()
    if src.id == dst.id:
        raise ValueError("Pick two different conversations.")
    old = db.scalars(select(AtlasLink).where(((AtlasLink.src_id == src.id) & (AtlasLink.dst_id == dst.id))
                                             | ((AtlasLink.src_id == dst.id) & (AtlasLink.dst_id == src.id)))).all()
    if kind == "none":
        for ln in old:
            db.delete(ln)
        db.commit()
        return f"Thread {src.id} and thread {dst.id} are {'no longer connected' if old else 'not connected'}."
    if kind not in LINK_KINDS:
        raise ValueError(f"A connection can be: {', '.join(LINK_KINDS)}, or none to remove it.")
    for ln in old:
        db.delete(ln)
    db.add(AtlasLink(user_id=user.id, src_id=src.id, dst_id=dst.id, kind=kind, why=str(a.get("why") or "").strip()[:500], by_person=True))
    db.commit()
    return f"Thread {src.id} (“{src.title}”) now {LINK_WORDS[kind]} thread {dst.id} (“{dst.title}”)."


THREAD = {"type": "string", "description": "A conversation in Atlas: its thread number (atlas_save, atlas_map and atlas_recall give it) or its title."}
PROJECT = {"type": "string", "description": "A project in Atlas: its id or name."}

TOOLS: list[Tool] = [
    Tool("atlas_recall", "What the person's Atlas remembers from their earlier conversations with Claude: where a project stands, where it "
         "was left off, the decisions that stand, open tasks and questions, and the passages of past conversations about a subject. "
         "Call it at the start of any conversation about their work, and whenever they refer to something done or decided before "
         "(“like we said”, “the plan from last week”), before you answer.",
         {"topic": {"type": "string", "description": "What this conversation is about, in a few words. Leave out for the active projects."},
          "project": PROJECT}, [], t_recall),
    Tool("atlas_save", "Keep this conversation in the person's Atlas, word for word, so it is remembered after the chat ends or gets "
         "long. Send the turns since your last save exactly as they were said: do not summarise, shorten or leave any out (long code "
         "or tool output may be cut to its key lines). Call it when something is decided or finished, about every ten turns, and "
         "before the conversation ends. The first call returns a thread number: send it with every later call from this conversation.",
         {"thread": THREAD, "title": {"type": "string", "description": "A short title for the conversation (first save)."},
          "claude_project": {"type": "string", "description": "The Claude project this chat is in, if it is in one."},
          "project": PROJECT,
          "turns": {"type": "array", "items": {"type": "object", "properties": {"role": {"type": "string", "enum": ["user", "assistant"]},
                                                                                 "text": {"type": "string"}}, "required": ["role", "text"]}}},
         ["turns"], t_save, writes=True),
    Tool("atlas_map", "The person's map of their work in Claude: every project with where it stands, the conversations in it, their "
         "state and how they connect. Use it for “what am I working on”, “what did I do on X”, or to find a conversation.",
         {"project": PROJECT}, [], t_map),
    Tool("atlas_thread", "Open one earlier conversation from Atlas to carry on with it: its summary, what was decided and is still open, "
         "what it connects to, and the conversation itself in parts of about 12,000 characters (the last part first).",
         {"thread": THREAD, "part": {"type": "integer", "description": "Which part of the conversation (default: the last)."}}, ["thread"], t_thread),
    Tool("atlas_item", "Change what Atlas remembers, when the person asks: close or reopen a task, mark a question answered, mark a "
         "decision superseded, reword an item, remove one, or add a new decision, task, question, highlight or milestone to a "
         "conversation. Item numbers come from atlas_recall and atlas_thread.",
         {"item": {"type": "integer", "description": "The item to change or remove. Leave out to add a new one."},
          "status": {"type": "string", "description": "task: open, done or dropped. question: open, answered or dropped. decision: active or superseded."},
          "text": {"type": "string", "description": "The new wording, or the text of a new item."},
          "remove": {"type": "boolean", "description": "True to remove the item."},
          "thread": THREAD, "kind": {"type": "string", "description": "For a new item: decision, task, question, highlight or milestone."}},
         [], t_item, writes=True),
    Tool("atlas_set_thread", "Change one conversation in Atlas, when the person asks: rename it, set its state (active, blocked, paused, "
         "done), or move it to another project (project “none” takes it out of its project).",
         {"thread": THREAD, "title": {"type": "string"}, "state": {"type": "string", "description": "active, blocked, paused or done."},
          "project": {"type": "string", "description": "The project to move it to: its id or name, or “none”."},
          "create_project": {"type": "boolean", "description": "True to create the project when no project has that name."}},
         ["thread"], t_set_thread, writes=True),
    Tool("atlas_set_project", "Change the projects in Atlas, when the person asks: create one, rename one, set its status (active, paused, "
         "done), or merge one into another (its conversations move and it is removed, which cannot be undone: confirm first).",
         {"project": PROJECT, "name": {"type": "string", "description": "Its new name."},
          "status": {"type": "string", "description": "active, paused or done."},
          "merge_into": {"type": "string", "description": "The project (id or name) this one is merged into."},
          "create": {"type": "string", "description": "The name of a new project to create."}},
         [], t_set_project, writes=True),
    Tool("atlas_link", "Connect two conversations in Atlas, change how they connect, or disconnect them, when the person asks. The "
         "first one continues, depends on, supersedes, duplicates or is related to the other.",
         {"thread": THREAD, "other": {"type": "string", "description": "The other conversation: its thread number or title."},
          "kind": {"type": "string", "description": "continues, related, depends_on, supersedes or duplicates; none removes the connection."},
          "why": {"type": "string", "description": "One line on how they connect."}},
         ["thread", "other"], t_link, writes=True),
]
BY_NAME = {t.name: t for t in TOOLS}

HELP = ("Atlas is this person's memory of everything they do in Claude, kept outside the chat so it is not lost when a "
        "conversation gets long or a new one starts. At the start of a conversation about their work, call atlas_recall with "
        "what it is about and go by what it returns. Keep the conversation with atlas_save (the turns word for word): when "
        "something is decided or finished, about every ten turns, and before the conversation ends. atlas_map shows all their "
        "projects and conversations; atlas_thread opens one to carry on. When the person asks to change what is remembered (close "
        "a task, reword a decision, rename or move a conversation, rename or merge a project, connect two conversations), use "
        "atlas_item, atlas_set_thread, atlas_set_project and atlas_link, and tell them what changed.")


# ── Claude Code: the sync hook ────────────────────────────────────────────────

def _skipped(s: AtlasSetting | None, cwd: str) -> bool:
    return not s or not s.capture_code or any(cwd == f or cwd.startswith(f.rstrip("/") + "/") for f in s.skip_folders or [])


def clean_shape(shape) -> dict | None:
    """What the hook says about how a session ran, cut to what the Sessions view uses and to a safe size."""
    if not isinstance(shape, dict):
        return None
    num = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) else None      # noqa: E731
    agents = [{"id": str(a.get("id") or "")[:40], "type": str(a.get("type") or "agent")[:40], "description": str(a.get("description") or "")[:200],
               "model": str(a.get("model") or "")[:60], "started": num(a.get("started")), "ms": num(a.get("ms")) or 0, "worked_ms": num(a.get("worked_ms")) or 0,
               "tokens": num(a.get("tokens")), "tools": num(a.get("tools")), "status": str(a.get("status") or "")[:20], "background": bool(a.get("background"))}
              for a in (shape.get("agents") or [])[:300] if isinstance(a, dict)]
    return {"turns": num(shape.get("turns")) or 0, "first": num(shape.get("first")), "last": num(shape.get("last")), "worked_ms": num(shape.get("worked_ms")) or 0,
            "created": num(shape.get("created")), "first_uuid": str(shape.get("first_uuid") or "")[:60], "models": [str(m)[:60] for m in (shape.get("models") or [])[:8]],
            "api_ms": num(shape.get("api_ms")), "tool_ms": num(shape.get("tool_ms")), "lines_added": num(shape.get("lines_added")),
            "lines_removed": num(shape.get("lines_removed")), "agents": agents,
            # how full the context got over time, where it was summarised, and what did the work
            "ctx": [[num(p[0]) or 0, num(p[1]) or 0] for p in (shape.get("ctx") or [])[:240] if isinstance(p, (list, tuple)) and len(p) == 2],
            "ctx_peak": num(shape.get("ctx_peak")) or 0, "ctx_last": num(shape.get("ctx_last")) or 0, "replies": num(shape.get("replies")) or 0,
            "tokens": {k: num((shape.get("tokens") or {}).get(k)) or 0 for k in ("out", "cached", "fresh")} if isinstance(shape.get("tokens"), dict) else None,
            "compactions": [{"at": num(c.get("at")), "trigger": str(c.get("trigger") or "")[:20], "pre": num(c.get("pre")), "post": num(c.get("post"))}
                            for c in (shape.get("compactions") or [])[:40] if isinstance(c, dict)],
            "by_model": [{"model": str(m.get("model") or "")[:60], "replies": num(m.get("replies")) or 0, "out": num(m.get("out")) or 0}
                         for m in (shape.get("by_model") or [])[:8] if isinstance(m, dict)],
            "tools": [{"name": str(x.get("name") or "")[:60], "n": num(x.get("n")) or 0} for x in (shape.get("tools") or [])[:10] if isinstance(x, dict)],
            "tool_calls": num(shape.get("tool_calls")) or 0}


def set_shape(db: Session, user: User, session_id: str, shape) -> bool:
    """Keep how a Claude Code session ran, on the thread Atlas already has for it."""
    t = db.scalar(select(AtlasThread).options(defer(AtlasThread.text)).where(AtlasThread.user_id == user.id, AtlasThread.origin == "claude_code",
                                                                             AtlasThread.external_id == session_id[:200]))
    clean = clean_shape(shape)
    if t is None or clean is None:
        return False
    t.shape = clean
    return True


def capture_code(db: Session, user: User, session_id: str, cwd: str, text: str, title: str, started_at, event: str, shape=None) -> bool:
    """A Claude Code session sent by the hook: kept when the person turned that on, and read once enough is new."""
    if _skipped(db.get(AtlasSetting, user.id), cwd) or not text.strip():
        return False
    fresh = db.scalar(select(AtlasThread.id).where(AtlasThread.user_id == user.id, AtlasThread.origin == "claude_code",
                                                   AtlasThread.external_id == session_id[:200])) is None
    t, _ = atlas.keep(db, user, "claude_code", session_id, text, title=title, folder=cwd, started_at=started_at)
    if (clean := clean_shape(shape)) is not None:
        t.shape = clean
    new = len(t.text) - t.read_upto
    go = new > 0 and (fresh or new >= atlas.WAIT_FOR or event in ("SessionEnd", "PreCompact"))
    if go:
        t.status = "queued"
    db.commit()
    if go:
        atlas.queue_thread(t.id)
    return True


def start_context(db: Session, user: User, cwd: str) -> str:
    """What a Claude Code session starting in this folder should know: the brief of the project this folder's sessions
    belong to, and the last conversation there."""
    if _skipped(db.get(AtlasSetting, user.id), cwd):
        return ""
    last = db.scalar(select(AtlasThread).options(defer(AtlasThread.text)).where(
        AtlasThread.user_id == user.id, AtlasThread.folder == cwd, AtlasThread.summary != "").order_by(AtlasThread.last_at.desc()))
    if last is None:
        return ""
    p = db.get(AtlasProject, last.project_id) if last.project_id else None
    return ("Context from Atlas (the person's memory of earlier Claude conversations in this folder; go by it, and if the Atlas "
            "connector is available use atlas_recall for more and atlas_thread to open a conversation):\n\n"
            + (project_brief(db, p) + "\n\n" if p else "")
            + f"The last conversation here: “{last.title}” (thread {last.id}, {_when(last.last_at)}, {last.state}).\n{last.summary}")
