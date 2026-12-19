"""Personal KB, phase 5: turn sources into ready-made documents (Studio), take a chat out (Markdown, Word), and share a
chat read-only by link.

Studio writes from the sources the person picks (or all ready ones), with the project's instructions, and saves the
result as a note in the project: it can be edited, searched and asked about like any other note. A share link opens
the chat read-only for anyone signed in to KB Curation who has the link; the owner can turn it off at any time.
"""
from __future__ import annotations

import io
import re
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import ai, personal as pk
from .db import get_db
from .models import PkChat, PkMessage, PkProject, PkSource, User, now
from .users import current_user

router = APIRouter(prefix="/api/personal")

BUDGET = 90_000          # characters of source text sent for one Studio document

KINDS: dict[str, tuple[str, str]] = {
    "briefing": ("Briefing", "Write a briefing document: a one-paragraph overview, then the key points under short headings, the "
                 "important numbers, dates and names, and what someone should do or decide next. End with open questions."),
    "faq": ("FAQ", "Write an FAQ: the 10 to 20 questions people are most likely to ask about this material, each with a short, "
            "complete answer. Group them under headings when there are clear themes."),
    "study_guide": ("Study guide", "Write a study guide: the main ideas explained simply, key terms with definitions, then 8 to "
                    "12 review questions with their answers at the end."),
    "timeline": ("Timeline", "Write a timeline of every dated event, deadline and change in the sources, oldest first, as a table "
                 "with columns Date | What happened | Source. Note anything undated that matters after the table."),
    "compare": ("Comparison", "Compare the sources side by side: where they agree, where they differ (a table works well), which "
                "is newer or more authoritative, and what that means in practice."),
}
STYLE = ("You write documents from a person's own files and notes, in Markdown. Use only what the sources say; when they don't "
         "cover something, say so rather than guessing. After each fact, name the source it came from in square brackets, "
         "like [Leave policy 2025]. Start with a level-1 heading for the document's title. No preamble.")


class StudioIn(BaseModel):
    kind: str
    source_ids: list[int] = []        # empty: every ready source in the project
    focus: str = ""                   # optional: what to focus on


@router.post("/projects/{pid}/studio")
def studio(pid: int, b: StudioIn, user: User = Depends(pk.pk_user), db: Session = Depends(get_db)):
    """Write a Studio document from the project's sources and save it as a note. Returns the note."""
    a = pk.access(db, user, pid)
    pk.need_upload(a)
    if b.kind not in KINDS:
        raise HTTPException(400, "Choose a briefing, FAQ, study guide, timeline or comparison.")
    if not ai.enabled():
        raise HTTPException(400, "The AI is off on this server, so Studio can't write documents.")
    q = select(PkSource).where(PkSource.project_id == pid, PkSource.status == "ready", PkSource.chunks > 0)
    if b.source_ids:
        q = q.where(PkSource.id.in_(b.source_ids))
    srcs = list(db.scalars(q.order_by(PkSource.updated_at.desc())))
    if not srcs:
        raise HTTPException(400, "There are no ready sources to write from. Add files, links or notes first.")
    if b.kind == "compare" and len(srcs) < 2:
        raise HTTPException(400, "Pick at least two sources to compare.")
    share = max(BUDGET // len(srcs), 2000)              # each source gets a fair part of the budget
    body = "\n\n".join(f"<source title=\"{s.title}\" kind=\"{s.kind}\" updated=\"{s.updated_at:%Y-%m-%d}\">\n{(s.text or '')[:share]}\n</source>"
                       for s in srcs)
    label, task = KINDS[b.kind]
    p = a.project
    system = STYLE + (f"\n\nThe project's owner set these instructions; follow them:\n{p.instructions}" if p.instructions else "")
    ask = f"{task}\n" + (f"Focus on: {b.focus.strip()[:500]}\n" if b.focus.strip() else "") + f"\nThe project is “{p.name}”.\n\n{body}"
    try:
        text = ai.ask(system, [{"role": "user", "content": ask}], kind="personal", max_tokens=8000, timeout=240, area="personal")
    except ai.AIError as e:
        raise HTTPException(502, f"The AI did not answer ({e}). Try again in a moment.")
    text = pk.tidy(text)
    m = re.match(r"#\s+(.+)", text)
    title = (m[1].strip() if m else f"{label}: {p.name}")[:200]
    note = PkSource(project_id=pid, user_id=user.id, kind="note", title=title, text=text, size=len(text.encode()), status="indexing",
                    tags=["studio", label.lower()])
    db.add(note)
    db.commit()
    pk.start(note.id)
    return {**pk.source_dict(note, user, user.name, full=True), "from_sources": [s.title for s in srcs]}


# ── exports ───────────────────────────────────────────────────────────────────

def _chat_and_messages(db: Session, user: User, pid: int, cid: int) -> tuple[PkProject, PkChat, list[PkMessage]]:
    a = pk.access(db, user, pid)
    c = pk.chat_in(db, a, user, cid)
    return a.project, c, list(db.scalars(select(PkMessage).where(PkMessage.chat_id == c.id).order_by(PkMessage.id)))


def _plain(text: str) -> str:
    return re.sub(r"\[(\d{1,3})\](?!\()", r"[\1]", text)


def as_markdown(p: PkProject, c: PkChat, msgs: list[PkMessage], by: str) -> str:
    out = [f"# {c.title}", f"_{p.name} · Personal KB · {by} · exported {now():%d %B %Y}_", ""]
    for m in msgs:
        who = "You" if m.role == "user" else ("Claude" if (m.meta or {}).get("via") else "Assistant")
        out += [f"## {who}", "", _plain(m.content.strip()), ""]
        if m.role == "assistant" and m.citations:
            out += ["**Sources**", ""] + [f"{x.get('n')}. {x.get('title')}: “{str(x.get('snippet', ''))[:240].strip()}…”" for x in m.citations] + [""]
    return "\n".join(out).strip() + "\n"


def _runs(par, text: str) -> None:
    """Markdown **bold** and `code` as Word runs (the rest as plain text)."""
    for part in re.split(r"(\*\*[^*]+\*\*|`[^`]+`)", text):
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            par.add_run(part[2:-2]).bold = True
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            r = par.add_run(part[1:-1])
            r.font.name = "Consolas"
        elif part:
            par.add_run(part)


def as_docx(p: PkProject, c: PkChat, msgs: list[PkMessage], by: str) -> bytes:
    from docx import Document
    from docx.shared import Pt, RGBColor

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    doc.add_heading(c.title, 0)
    meta = doc.add_paragraph(f"{p.name} · Personal KB · {by} · exported {now():%d %B %Y}")
    meta.runs[0].font.color.rgb = RGBColor(0x6B, 0x6B, 0x6B)
    for m in msgs:
        doc.add_heading("You" if m.role == "user" else ("Claude" if (m.meta or {}).get("via") else "Assistant"), level=2)
        in_code = False
        for line in m.content.strip().split("\n"):
            if line.strip().startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                r = doc.add_paragraph().add_run(line)
                r.font.name = "Consolas"
                r.font.size = Pt(9.5)
            elif re.match(r"#{1,4}\s", line):
                doc.add_heading(re.sub(r"^#+\s*", "", line), level=3)
            elif re.match(r"\s*[-*]\s", line):
                _runs(doc.add_paragraph(style="List Bullet"), re.sub(r"^\s*[-*]\s+", "", line))
            elif re.match(r"\s*\d+\.\s", line):
                _runs(doc.add_paragraph(style="List Number"), re.sub(r"^\s*\d+\.\s+", "", line))
            elif re.match(r"\s*\|", line):
                if not re.match(r"\s*\|[\s:|-]+\|\s*$", line):    # a table row as a line (not the --- row)
                    _runs(doc.add_paragraph(), " · ".join(x.strip() for x in line.strip().strip("|").split("|")))
            elif line.strip():
                _runs(doc.add_paragraph(), line)
        if m.role == "assistant" and m.citations:
            s = doc.add_paragraph()
            s.add_run("Sources: ").bold = True
            s.add_run("; ".join(f"[{x.get('n')}] {x.get('title')}" for x in m.citations))
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@router.get("/projects/{pid}/chats/{cid}/export")
def export_chat(pid: int, cid: int, format: str = "md", user: User = Depends(pk.pk_user), db: Session = Depends(get_db)):
    p, c, msgs = _chat_and_messages(db, user, pid, cid)
    by = pk.name_of(db, c.user_id)
    name = re.sub(r"[^\w\- ]+", "", c.title).strip()[:80] or "chat"
    if format == "docx":
        return Response(as_docx(p, c, msgs, by), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f'attachment; filename="{name}.docx"'})
    if format == "md":
        return Response(as_markdown(p, c, msgs, by), media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}.md"'})
    raise HTTPException(400, "Choose md or docx. For a PDF, use Print and Save as PDF.")


# ── share links ───────────────────────────────────────────────────────────────

def _own(db: Session, user: User, pid: int, cid: int) -> PkChat:
    c = pk.chat_in(db, pk.access(db, user, pid), user, cid)
    if c.user_id != user.id:
        raise HTTPException(403, "Only the person who asked can share a chat.")
    return c


@router.post("/projects/{pid}/chats/{cid}/share")
def share(pid: int, cid: int, user: User = Depends(pk.pk_user), db: Session = Depends(get_db)):
    """Turn on a read-only link (the same link again if it's already on)."""
    c = _own(db, user, pid, cid)
    if not c.share_token:
        c.share_token, c.shared_at = secrets.token_urlsafe(18), now()
        db.commit()
    return {"token": c.share_token, "shared_at": c.shared_at}


@router.delete("/projects/{pid}/chats/{cid}/share")
def unshare(pid: int, cid: int, user: User = Depends(pk.pk_user), db: Session = Depends(get_db)):
    c = _own(db, user, pid, cid)
    c.share_token, c.shared_at = None, None
    db.commit()
    return {"token": None}


@router.get("/shared/{token}")
def shared(token: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """A shared chat, read-only, for anyone signed in who has the link. 404 once it's turned off."""
    c = db.scalar(select(PkChat).where(PkChat.share_token == token)) if len(token) >= 16 else None
    if c is None:
        raise HTTPException(404, "This link isn't shared any more, or it never was.")
    p = db.get(PkProject, c.project_id) if c.project_id else None
    msgs = db.scalars(select(PkMessage).where(PkMessage.chat_id == c.id).order_by(PkMessage.id))
    return {"title": c.title, "project": p.name if p else "Team KB", "by": pk.name_of(db, c.user_id), "shared_at": c.shared_at,
            "mine": c.user_id == user.id,
            "messages": [{"id": m.id, "role": m.role, "content": m.content, "at": m.created_at, "citations": m.citations or [],
                          "meta": {k: v for k, v in (m.meta or {}).items() if k in ("steps", "via")}} for m in msgs]}



# ── usage ─────────────────────────────────────────────────────────────────────

def _month(month: str) -> tuple[datetime, datetime]:
    """The first moment of a month (YYYY-MM, default this one) and of the next, in UTC."""
    try:
        start = datetime.strptime(month, "%Y-%m").replace(tzinfo=timezone.utc) if month else now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    except ValueError:
        raise HTTPException(400, "Give the month as YYYY-MM.")
    return start, (start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1))


def usage_of(db: Session, uid: int, start: datetime, end: datetime) -> dict:
    """What one person did in Personal KB in [start, end), and what they keep there now."""
    days = dict(db.execute(select(func.date(PkMessage.created_at), func.count()).join(PkChat, PkChat.id == PkMessage.chat_id)
                           .where(PkChat.user_id == uid, PkMessage.role == "user", PkMessage.created_at >= start, PkMessage.created_at < end)
                           .group_by(func.date(PkMessage.created_at))).all())
    mine = select(PkProject.id).where(PkProject.owner_id == uid)
    return {
        "questions": sum(days.values()),
        "chats": db.scalar(select(func.count()).select_from(PkChat).where(PkChat.user_id == uid, PkChat.created_at >= start, PkChat.created_at < end)) or 0,
        "studio": db.scalar(select(func.count()).select_from(PkSource).where(PkSource.user_id == uid, PkSource.created_at >= start, PkSource.created_at < end,
                                                                           PkSource.tags.contains(["studio"]))) or 0,
        "added": db.scalar(select(func.count()).select_from(PkSource).where(PkSource.user_id == uid, PkSource.created_at >= start, PkSource.created_at < end)) or 0,
        "projects": db.scalar(select(func.count()).select_from(PkProject).where(PkProject.owner_id == uid)) or 0,
        "sources": db.scalar(select(func.count()).select_from(PkSource).where(PkSource.project_id.in_(mine))) or 0,
        "bytes": db.scalar(select(func.coalesce(func.sum(PkSource.size), 0)).where(PkSource.project_id.in_(mine))) or 0,
        "days": [{"day": d.isoformat(), "questions": n} for d, n in sorted(days.items())],
    }


@router.get("/usage")
def my_usage(month: str = "", user: User = Depends(pk.pk_user), db: Session = Depends(get_db)):
    """Your Personal KB use this month (or `month`): questions, chats, Studio documents, sources added, and what you keep."""
    start, end = _month(month)
    return {"month": start.strftime("%Y-%m"), **usage_of(db, user.id, start, end)}


@router.get("/usage/everyone")
def everyone_usage(month: str = "", user: User = Depends(pk.pk_user), db: Session = Depends(get_db)):
    """Admins: everyone's Personal KB use for the month, busiest first."""
    if not user.is_admin:
        raise HTTPException(403, "Admins only")
    start, end = _month(month)
    people = db.scalars(select(User).where(or_(User.is_admin.is_(True), User.personal_kb.is_(True))).order_by(User.name)).all()
    rows = [{"id": u.id, "name": u.name, **{k: v for k, v in usage_of(db, u.id, start, end).items() if k != "days"}} for u in people]
    rows.sort(key=lambda r: (-r["questions"], r["name"].lower()))
    return {"month": start.strftime("%Y-%m"), "people": rows,
            "total": {k: sum(r[k] for r in rows) for k in ("questions", "chats", "studio", "added", "sources", "bytes")}}
