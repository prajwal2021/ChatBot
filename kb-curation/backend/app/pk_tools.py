"""Personal KB in Claude: the connector's tools for someone's Personal KB projects and chats (orbit_connect serves them
next to Orbit's). With them a person opens one of their Personal KB chats in claude.ai, Claude Desktop or Claude Code
and carries on there: Claude loads the conversation with its cited passages, searches and reads the same sources, and
saves the continuation back into the chat, where it shows as "From Claude".

Every tool works only on what the person can open in the app: projects they own or are in (public ones they visit, to
read), and their own chats. Saving goes only into their own chats.
"""
from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from fastapi import HTTPException

from . import personal as pk, work_core as core
from .models import PkChat, PkChunk, PkMember, PkMessage, PkProject, PkSource, User, now
from .work_tools import Tool

READ_CHARS = 12000          # how much of a source one pk_read_source call returns


def can_use(user: User) -> bool:
    return bool(user.is_admin or user.personal_kb)


def _mine(db: Session, user: User):
    return select(PkProject.id).where(or_(PkProject.owner_id == user.id, PkProject.id.in_(select(PkMember.project_id).where(PkMember.user_id == user.id))))


def _project(db: Session, user: User, ref) -> pk.Access:
    """A project by id or name (any case), that this person can open."""
    ref = str(ref or "").strip()
    if ref.isdigit():
        return pk.access(db, user, int(ref))
    p = db.scalar(select(PkProject).where(PkProject.id.in_(_mine(db, user)), func.lower(PkProject.name) == ref.lower()))
    if p is None:
        p = db.scalar(select(PkProject).where(PkProject.id.in_(_mine(db, user)), PkProject.name.ilike(f"%{ref}%")).order_by(PkProject.updated_at.desc()))
    if p is None:
        raise HTTPException(404, f"No Personal KB project of yours matches “{ref}”. Use pk_projects to see them.")
    return pk.access(db, user, p.id)


def _chat(db: Session, user: User, ref) -> PkChat:
    """One of this person's own project chats, by id or title."""
    ref = str(ref or "").strip()
    q = select(PkChat).where(PkChat.user_id == user.id, PkChat.project_id.is_not(None))
    c = db.scalar(q.where(PkChat.id == int(ref))) if ref.isdigit() else (
        db.scalar(q.where(func.lower(PkChat.title) == ref.lower())) or db.scalar(q.where(PkChat.title.ilike(f"%{ref}%")).order_by(PkChat.updated_at.desc())))
    if c is None:
        raise HTTPException(404, f"No Personal KB chat of yours matches “{ref}”. Use pk_chats to find it.")
    pk.access(db, user, c.project_id)                           # still in that project
    return c


def _when(t) -> str:
    return t.strftime("%b %-d %Y, %H:%M UTC") if t else ""


def t_projects(db: Session, ctx: core.Ctx, a: dict) -> str:
    rows = db.scalars(select(PkProject).where(PkProject.id.in_(_mine(db, ctx.user))).order_by(PkProject.updated_at.desc())).all()
    if not rows:
        return "You have no Personal KB projects yet."
    out = []
    for p in rows:
        files = db.scalar(select(func.count()).select_from(PkSource).where(PkSource.project_id == p.id)) or 0
        chats = db.scalar(select(func.count()).select_from(PkChat).where(PkChat.project_id == p.id, PkChat.user_id == ctx.user.id)) or 0
        line = f"- {p.name} (id {p.id}){' · ' + p.description if p.description else ''} · {files} sources · {chats} of your chats"
        if p.instructions:
            line += f"\n  Instructions: {p.instructions[:300]}"
        out.append(line)
    return "Your Personal KB projects:\n" + "\n".join(out)


def t_chats(db: Session, ctx: core.Ctx, a: dict) -> str:
    q = select(PkChat, PkProject.name).join(PkProject, PkProject.id == PkChat.project_id).where(PkChat.user_id == ctx.user.id)
    if a.get("project"):
        q = q.where(PkChat.project_id == _project(db, ctx.user, a["project"]).project.id)
    if a.get("starred"):
        q = q.where(PkChat.starred.is_(True))
    if a.get("query"):
        w = f"%{str(a['query']).strip()}%"
        q = q.where(or_(PkChat.title.ilike(w), PkChat.id.in_(select(PkMessage.chat_id).where(PkMessage.content.ilike(w)))))
    rows = db.execute(q.order_by(PkChat.updated_at.desc()).limit(min(int(a.get("limit") or 20), 50))).all()
    if not rows:
        return "No chats match."
    return "Your Personal KB chats, newest first:\n" + "\n".join(
        f"- “{c.title}” (chat {c.id}) in {name} · {_when(c.updated_at)}{' · starred' if c.starred else ''}" for c, name in rows)


def t_open_chat(db: Session, ctx: core.Ctx, a: dict) -> str:
    c = _chat(db, ctx.user, a["chat"])
    acc = pk.access(db, ctx.user, c.project_id)
    p = acc.project
    msgs = db.scalars(select(PkMessage).where(PkMessage.chat_id == c.id).order_by(PkMessage.id)).all()
    keep = int(a.get("last") or 0)
    if keep > 0:
        msgs = msgs[-keep:]
    srcs = db.execute(select(PkSource.id, PkSource.title, PkSource.kind, PkSource.status).where(PkSource.project_id == p.id)
                      .order_by(PkSource.updated_at.desc()).limit(60)).all()
    head = [f"# Personal KB chat: “{c.title}” (chat {c.id})", f"Project: {p.name} (id {p.id}){' · ' + p.description if p.description else ''}"]
    if p.instructions:
        head.append(f"The project's instructions (follow them while you continue):\n{p.instructions}")
    head.append("Sources in the project: " + ("; ".join(f"[source {i}] {t}{'' if st == 'ready' else ' (' + st + ')'}" for i, t, _, st in srcs) or "none"))
    body = []
    for m in msgs:
        who = "You" if m.role == "user" else ("Claude (continued here)" if (m.meta or {}).get("via") else "Assistant")
        body.append(f"## {who} · {_when(m.created_at)}\n{m.content.strip()}")
        if m.role == "assistant" and m.citations:
            body.append("Cited: " + " ".join(f"[{x.get('n')}] “{x.get('title')}” (source {x.get('source_id')}): {str(x.get('snippet', ''))[:300]}" for x in m.citations))
    tail = ("To carry on: answer the next question from the project's sources (pk_search, pk_read_source), cite them by their "
            "title, and when the person is done or asks, save the new turns back with pk_save_to_chat (chat "
            f"{c.id}) so they show in Personal KB.")
    return "\n\n".join([*head, *body, tail])


def t_search(db: Session, ctx: core.Ctx, a: dict) -> str:
    if a.get("chat"):
        pids = [_chat(db, ctx.user, a["chat"]).project_id]
    elif a.get("project"):
        pids = [_project(db, ctx.user, a["project"]).project.id]
    else:
        pids = list(db.scalars(_mine(db, ctx.user)))
    if not pids:
        return "You have no Personal KB projects to search."
    found = pk.search(db, pids, str(a["query"]), None)
    if not found:
        return "Nothing in those sources matches. Try other words, or pk_read_source to read a source in full."
    return "\n\n".join(f"[{i}] “{p['title']}” (source {p['source_id']}, passage {p['position'] + 1}, added by {p['by']}, project {p['project']}):\n{p['text']}"
                       for i, p in enumerate(found, 1))


def t_read_source(db: Session, ctx: core.Ctx, a: dict) -> str:
    s = db.get(PkSource, int(a["source"])) if str(a.get("source", "")).isdigit() else None
    if s is None:
        raise HTTPException(404, "Give the source's id (pk_open_chat and pk_search list them).")
    pk.access(db, ctx.user, s.project_id)
    if s.status != "ready":
        return f"“{s.title}” is {'still being read' if s.status == 'indexing' else 'not readable: ' + (s.error or 'no text')}."
    text = "\n\n".join(db.scalars(select(PkChunk.text).where(PkChunk.source_id == s.id).order_by(PkChunk.position)))
    part = max(int(a.get("part") or 1), 1)
    parts = max((len(text) + READ_CHARS - 1) // READ_CHARS, 1)
    chunk = text[(part - 1) * READ_CHARS: part * READ_CHARS]
    more = f"\n\n(part {part} of {parts}; ask for part {part + 1} to read on)" if part < parts else ""
    return f"# “{s.title}” (source {s.id}) · part {part} of {parts}\n\n{chunk}{more}" if chunk else f"“{s.title}” has {parts} parts."


def t_save(db: Session, ctx: core.Ctx, a: dict) -> str:
    """Append what was said in Claude to the Personal KB chat (or start a new chat in a project)."""
    turns = a.get("turns") or []
    if not isinstance(turns, list) or not turns:
        raise ValueError("turns must be a list of {question, answer}")
    if a.get("chat"):
        c = _chat(db, ctx.user, a["chat"])
    elif a.get("project"):
        acc = _project(db, ctx.user, a["project"])
        c = PkChat(project_id=acc.project.id, user_id=ctx.user.id, visitor=acc.role == "visitor",
                   title=str(a.get("title") or turns[0].get("question") or "From Claude").strip()[:200])
        db.add(c)
        db.flush()
    else:
        raise ValueError("give chat (to continue one) or project (to start a new chat)")
    n = 0
    for t in turns[:20]:
        q, ans = str((t or {}).get("question") or "").strip(), str((t or {}).get("answer") or "").strip()
        if not q or not ans:
            continue
        db.add(PkMessage(chat_id=c.id, user_id=ctx.user.id, role="user", content=q[:20000], source_ids=[], meta={"via": ctx.via}))
        db.add(PkMessage(chat_id=c.id, user_id=ctx.user.id, role="assistant", content=ans[:60000], citations=[], source_ids=[], meta={"via": ctx.via}))
        n += 1
    if not n:
        raise ValueError("each turn needs a question and an answer")
    c.updated_at = now()
    return f"Saved {n} {'turn' if n == 1 else 'turns'} to “{c.title}” (chat {c.id}). They show in Personal KB, marked “From {ctx.via}”."


CHAT = {"type": "string", "description": "A Personal KB chat: its id (from pk_chats or the Open in Claude link) or its title."}
PROJ = {"type": "string", "description": "A Personal KB project: its id or name."}

TOOLS: list[Tool] = [
    Tool("pk_projects", "List the person's Personal KB projects (their own files and notes, alone or with a team), with each one's instructions.",
         {}, [], t_projects),
    Tool("pk_chats", "Find the person's Personal KB chats, newest first: all of them, in one project, starred ones, or ones mentioning some words.",
         {"project": PROJ, "starred": {"type": "boolean"}, "query": {"type": "string", "description": "Words in the title or anything said."},
          "limit": {"type": "integer", "description": "At most this many (default 20)."}}, [], t_chats),
    Tool("pk_open_chat", "Load one of the person's Personal KB chats to continue it here: every question and answer with the passages each "
         "answer cited, the project's instructions and its list of sources. Use this first when the person asks to continue or pick up a "
         "Personal KB chat.", {"chat": CHAT, "last": {"type": "integer", "description": "Only the last N messages (default: all)."}}, ["chat"], t_open_chat),
    Tool("pk_search", "Search the passages of the person's Personal KB sources (keywords and meaning). Scope it to a chat's project, one "
         "project, or every project they are in.", {"query": {"type": "string"}, "chat": CHAT, "project": PROJ}, ["query"], t_search),
    Tool("pk_read_source", "Read one Personal KB source (a file or note) in full, in parts of about 12,000 characters.",
         {"source": {"type": "string", "description": "The source's id, as pk_open_chat or pk_search give it."},
          "part": {"type": "integer", "description": "Which part (default 1)."}}, ["source"], t_read_source),
    Tool("pk_save_to_chat", "Save what was said here back into Personal KB, so it shows there: each turn's question and your full answer, "
         "added to the end of a chat (chat), or as a new chat in a project (project, title). Only when the person asks, or before they leave "
         "a continued chat.", {"chat": CHAT, "project": PROJ, "title": {"type": "string", "description": "For a new chat."},
                               "turns": {"type": "array", "items": {"type": "object", "properties": {"question": {"type": "string"}, "answer": {"type": "string"}},
                                                                    "required": ["question", "answer"]}}},
         ["turns"], t_save, writes=True),
]
BY_NAME = {t.name: t for t in TOOLS}
