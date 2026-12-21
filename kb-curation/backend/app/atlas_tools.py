"""Atlas in Claude: the connector's tools for a person's memory map (orbit_connect serves them next to Orbit's and
Personal KB's), and what the Claude Code hook gets and gives.

In: atlas_save keeps the conversation Claude is in (its turns, word for word), and the Claude Code sync hook sends every
session by itself once the person turns that on. Out: atlas_recall gives Claude what is remembered about a subject
before it answers, atlas_map the whole map, atlas_thread one conversation to carry on with.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer

from . import atlas, work_core as core
from .atlas_models import AtlasItem, AtlasLink, AtlasProject, AtlasSetting, AtlasThread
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
            out.append(f"{label}:\n" + "\n".join(f"- {i.text} (thread {tid}, “{title}”)" for i, title, tid in rows))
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
                f"- [{i.kind}{', ' + i.status if i.status else ''}] {i.text} (thread {t.id}, “{t.title}”, {_when(t.last_at)})" for i, t in items))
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
        head.append("Remembered from it:\n" + "\n".join(f"- [{i.kind}{', ' + i.status if i.status else ''}] {i.text}" for i in items))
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
]
BY_NAME = {t.name: t for t in TOOLS}

HELP = ("Atlas is this person's memory of everything they do in Claude, kept outside the chat so it is not lost when a "
        "conversation gets long or a new one starts. At the start of a conversation about their work, call atlas_recall with "
        "what it is about and go by what it returns. Keep the conversation with atlas_save (the turns word for word): when "
        "something is decided or finished, about every ten turns, and before the conversation ends. atlas_map shows all their "
        "projects and conversations; atlas_thread opens one to carry on.")


# ── Claude Code: the sync hook ────────────────────────────────────────────────

def _skipped(s: AtlasSetting | None, cwd: str) -> bool:
    return not s or not s.capture_code or any(cwd == f or cwd.startswith(f.rstrip("/") + "/") for f in s.skip_folders or [])


def capture_code(db: Session, user: User, session_id: str, cwd: str, text: str, title: str, started_at, event: str) -> bool:
    """A Claude Code session sent by the hook: kept when the person turned that on, and read once enough is new."""
    if _skipped(db.get(AtlasSetting, user.id), cwd) or not text.strip():
        return False
    fresh = db.scalar(select(AtlasThread.id).where(AtlasThread.user_id == user.id, AtlasThread.origin == "claude_code",
                                                   AtlasThread.external_id == session_id[:200])) is None
    t, _ = atlas.keep(db, user, "claude_code", session_id, text, title=title, folder=cwd, started_at=started_at)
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
