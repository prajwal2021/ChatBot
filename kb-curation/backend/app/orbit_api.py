"""Orbit's web routes: the overview, logging work in plain words, the Inbox of Claude sessions, Orbit's chats, memory
export, the claude.ai import and connecting Claude. Projects and issues themselves are Worklog's routes (work_api).
Signed in with the KB Curation cookie; on for whoever has Personal KB."""
from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import ai, orbit_ai, work_core as core
from .db import get_db
from .models import User, now
from .users import connect_user, work_user
from .work_models import OrbitChat, OrbitFolder, OrbitMessage, OrbitSession, OrbitToken, WorkChange, WorkProject

router = APIRouter(prefix="/api/orbit")


@router.get("/overview")
def overview(user: User = Depends(work_user), db: Session = Depends(get_db)):
    return core.overview(db, user)


@router.get("/people")
def people(user: User = Depends(work_user), db: Session = Depends(get_db)):
    return [{"id": u.id, "name": u.name} for u in db.scalars(select(User).where(User.id != user.id).order_by(User.name))]


@router.get("/search")
def search(q: str, user: User = Depends(work_user), db: Session = Depends(get_db)):
    return core.search(db, user, q)


class LogIn(BaseModel):
    text: str = Field(min_length=3, max_length=20000)
    project_id: int | None = None


@router.post("/log")
def log_work(b: LogIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    """Tell Orbit what you did in plain words; the AI files it."""
    hint = core.get_project(db, user, b.project_id, "edit") if b.project_id else None
    ctx = core.Ctx(user, origin="app")
    try:
        r = orbit_ai.log_text(db, ctx, b.text, hint)
    except ai.AIError as e:
        raise HTTPException(503, str(e)) from e
    return r | {"change_ids": ctx.changes}


class UndoIn(BaseModel):
    change_ids: list[int]


@router.post("/undo")
def undo(b: UndoIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    n = core.undo(db, user, b.change_ids)
    db.commit()
    return {"undone": n}


@router.get("/changes")
def changes(project_id: int | None = None, issue_id: int | None = None, session_id: int | None = None, user: User = Depends(work_user),
            db: Session = Depends(get_db)):
    q = select(WorkChange).where(WorkChange.project_id.in_(core.visible_ids(user)) | (WorkChange.user_id == user.id))
    if project_id:
        q = q.where(WorkChange.project_id == project_id)
    if issue_id:
        q = q.where(WorkChange.issue_id == issue_id)
    if session_id:
        q = q.where(WorkChange.session_id == session_id)
    rows = db.scalars(q.order_by(WorkChange.id.desc()).limit(150)).all()
    return [change_dict(c, user) for c in rows]


def change_dict(c: WorkChange, user: User) -> dict:
    return {"id": c.id, "what": c.what, "actor": c.actor, "project_id": c.project_id, "issue_id": c.issue_id, "session_id": c.session_id,
            "before": c.before, "after": c.after, "undone": c.undone, "created_at": c.created_at, "can_undo": not c.undone and c.user_id == user.id}


# ── inbox: what came in from Claude ───────────────────────────────────────────

ORIGIN = {"claude_code": "Claude Code", "claude_ai": "claude.ai", "connector": "Claude (connector)", "import": "claude.ai import",
          "app": "Orbit", "chat": "Orbit chat"}


def session_dict(s: OrbitSession) -> dict:
    return {"id": s.id, "origin": s.origin, "origin_label": ORIGIN.get(s.origin, s.origin), "title": s.title or "Untitled", "folder": s.folder,
            "summary": s.summary, "status": s.status, "note": s.note, "project_id": s.project_id, "has_text": bool(s.text),
            "chars": len(s.text or ""), "started_at": s.started_at, "created_at": s.created_at, "updated_at": s.updated_at}


@router.get("/inbox")
def inbox(status: str = "", user: User = Depends(work_user), db: Session = Depends(get_db)):
    q = select(OrbitSession).where(OrbitSession.user_id == user.id)
    if status:
        q = q.where(OrbitSession.status == status)
    rows = db.scalars(q.order_by(OrbitSession.updated_at.desc()).limit(300)).all()
    nchanges = dict(db.execute(select(WorkChange.session_id, func.count()).where(WorkChange.session_id.in_([s.id for s in rows]),
                                                                                 WorkChange.undone.is_(False)).group_by(WorkChange.session_id)).all()) if rows else {}
    pn = {i: f"{k} · {n}" for i, k, n in db.execute(select(WorkProject.id, WorkProject.key, WorkProject.name).where(WorkProject.id.in_(core.visible_ids(user))))}
    counts = dict(db.execute(select(OrbitSession.status, func.count()).where(OrbitSession.user_id == user.id).group_by(OrbitSession.status)).all())
    return {"sessions": [session_dict(s) | {"changes": nchanges.get(s.id, 0), "project": pn.get(s.project_id)} for s in rows], "counts": counts}


@router.get("/sessions/{sid}")
def session(sid: int, user: User = Depends(work_user), db: Session = Depends(get_db)):
    s = db.get(OrbitSession, sid)
    if not s or s.user_id != user.id:
        raise HTTPException(404, "Not found")
    return session_dict(s) | {"text": s.text[-50000:]}


class ReadIn(BaseModel):
    session_ids: list[int]
    project_id: int | None = None


@router.post("/sessions/read")
def read_sessions(b: ReadIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    """Read these sessions now (picked from the Inbox, or read again), optionally into a given project."""
    if not ai.enabled():
        raise HTTPException(503, ai.off_message())
    if b.project_id:
        core.get_project(db, user, b.project_id, "edit")
    ids = []
    for s in db.scalars(select(OrbitSession).where(OrbitSession.id.in_(b.session_ids), OrbitSession.user_id == user.id)):
        if not s.text:
            continue
        s.read_upto, s.status, s.note = 0, "new", ""
        if b.project_id:
            s.project_id = b.project_id
        ids.append(s.id)
    db.commit()
    for sid in ids:
        orbit_ai.queue_session(sid)
    return {"queued": len(ids)}


@router.post("/sessions/{sid}/undo")
def undo_session(sid: int, user: User = Depends(work_user), db: Session = Depends(get_db)):
    s = db.get(OrbitSession, sid)
    if not s or s.user_id != user.id:
        raise HTTPException(404, "Not found")
    ids = db.scalars(select(WorkChange.id).where(WorkChange.session_id == sid)).all()
    n = core.undo(db, user, list(ids))
    s.status, s.note = "undone", "Its changes were undone."
    db.commit()
    return {"undone": n}


@router.delete("/sessions/{sid}")
def delete_session(sid: int, keep_work: bool = True, user: User = Depends(work_user), db: Session = Depends(get_db)):
    """Forget a session: its text always; its changes too unless keep_work."""
    s = db.get(OrbitSession, sid)
    if not s or s.user_id != user.id:
        raise HTTPException(404, "Not found")
    if not keep_work:
        core.undo(db, user, list(db.scalars(select(WorkChange.id).where(WorkChange.session_id == sid))))
    db.delete(s)
    db.commit()
    return {"ok": True}


# ── memory out ────────────────────────────────────────────────────────────────

@router.get("/memory", response_class=PlainTextResponse)
def memory(project_id: int | None = None, team: bool = True, user: User = Depends(work_user), db: Session = Depends(get_db)):
    return core.memory(db, user, project_id, team)


# ── import a claude.ai export ─────────────────────────────────────────────────

def _conversations(raw: bytes, filename: str) -> list[dict]:
    if filename.lower().endswith(".zip") or raw[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            name = next((n for n in z.namelist() if n.rsplit("/", 1)[-1] == "conversations.json"), None)
            if not name:
                raise HTTPException(400, "That export has no conversations.json.")
            raw = z.read(name)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise HTTPException(400, "That isn't a Claude export (conversations.json or the .zip).") from e
    if not isinstance(data, list):
        raise HTTPException(400, "That isn't a Claude export (conversations.json or the .zip).")
    return data


def _message_text(m: dict) -> str:
    if isinstance(m.get("content"), list):
        parts = [c.get("text", "") for c in m["content"] if isinstance(c, dict) and c.get("type") == "text"]
        if any(parts):
            return "\n".join(p for p in parts if p)
    return m.get("text") or ""


def conversation_text(c: dict) -> str:
    out = []
    for m in c.get("chat_messages") or []:
        who = "Person" if m.get("sender") == "human" else "Claude"
        t = _message_text(m).strip()
        if t:
            out.append(f"{who}: {t}")
    return "\n\n".join(out)


@router.post("/import/claude-ai")
async def import_claude_ai(file: UploadFile = File(...), user: User = Depends(work_user), db: Session = Depends(get_db)):
    """Take a claude.ai export and list its conversations in the Inbox, waiting to be picked. Nothing is read yet."""
    raw = await file.read()
    if len(raw) > 200 * 1024 * 1024:
        raise HTTPException(413, "That export is over 200 MB.")
    added = updated = 0
    for c in _conversations(raw, file.filename or ""):
        if not isinstance(c, dict) or not c.get("uuid"):
            continue
        text = conversation_text(c)
        if not text:
            continue
        s = db.scalar(select(OrbitSession).where(OrbitSession.user_id == user.id, OrbitSession.origin == "import", OrbitSession.external_id == c["uuid"]))
        started = _ts(c.get("created_at"))
        if s is None:
            db.add(OrbitSession(user_id=user.id, origin="import", external_id=c["uuid"], title=(c.get("name") or "Untitled chat")[:300],
                                text=text, status="waiting", started_at=started, updated_at=_ts(c.get("updated_at")) or now()))
            added += 1
        elif len(text) > len(s.text or ""):
            s.text, s.updated_at = text, _ts(c.get("updated_at")) or now()
            if s.status in ("applied", "nothing"):
                s.status = "waiting"
            updated += 1
    db.commit()
    return {"added": added, "updated": updated}


def _ts(v) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")) if v else None
    except ValueError:
        return None


# ── chats in Orbit ────────────────────────────────────────────────────────────

class ChatIn(BaseModel):
    context: dict = {}
    title: str = ""


class MsgIn(BaseModel):
    content: str = Field(min_length=1, max_length=8000)


def _chat(db: Session, user: User, cid: int) -> OrbitChat:
    c = db.get(OrbitChat, cid)
    if not c or c.user_id != user.id:
        raise HTTPException(404, "Chat not found")
    return c


def msg_dict(m: OrbitMessage) -> dict:
    return {"id": m.id, "role": m.role, "content": m.content, "steps": m.steps or [], "change_ids": m.change_ids or [], "created_at": m.created_at}


@router.get("/chats")
def chats(user: User = Depends(work_user), db: Session = Depends(get_db)):
    return [{"id": c.id, "title": c.title, "context": c.context, "updated_at": c.updated_at}
            for c in db.scalars(select(OrbitChat).where(OrbitChat.user_id == user.id).order_by(OrbitChat.updated_at.desc()).limit(100))]


@router.post("/chats")
def new_chat(b: ChatIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    c = OrbitChat(user_id=user.id, title=b.title or "New chat", context=b.context or {})
    db.add(c)
    db.commit()
    return {"id": c.id, "title": c.title, "context": c.context, "messages": []}


@router.get("/chats/{cid}")
def get_chat(cid: int, user: User = Depends(work_user), db: Session = Depends(get_db)):
    c = _chat(db, user, cid)
    ms = db.scalars(select(OrbitMessage).where(OrbitMessage.chat_id == cid).order_by(OrbitMessage.id)).all()
    return {"id": c.id, "title": c.title, "context": c.context, "messages": [msg_dict(m) for m in ms]}


@router.patch("/chats/{cid}")
def edit_chat(cid: int, b: ChatIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    c = _chat(db, user, cid)
    c.context = b.context or {}
    if b.title:
        c.title = b.title[:200]
    db.commit()
    return {"id": c.id, "title": c.title, "context": c.context}


@router.delete("/chats/{cid}")
def delete_chat(cid: int, user: User = Depends(work_user), db: Session = Depends(get_db)):
    db.delete(_chat(db, user, cid))
    db.commit()
    return {"ok": True}


@router.post("/chats/{cid}/messages")
def send(cid: int, b: MsgIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    c = _chat(db, user, cid)
    if not ai.enabled():
        raise HTTPException(503, ai.off_message())
    db.add(OrbitMessage(chat_id=cid, role="user", content=b.content))
    if c.title == "New chat":
        c.title = b.content[:80]
    c.updated_at = now()
    db.commit()
    history = [{"role": m.role, "content": m.content} for m in db.scalars(select(OrbitMessage).where(OrbitMessage.chat_id == cid).order_by(OrbitMessage.id))]
    r = orbit_ai.chat(db, user, cid, history, c.context)
    m = orbit_ai.save_reply(db, cid, r)
    return msg_dict(m)


# ── connecting Claude ─────────────────────────────────────────────────────────

class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


@router.get("/connect")
def connect(user: User = Depends(connect_user), db: Session = Depends(get_db)):
    from .orbit_connect import api_base, web_base
    toks = db.scalars(select(OrbitToken).where(OrbitToken.user_id == user.id, OrbitToken.revoked.is_(False), OrbitToken.kind != "refresh")
                      .order_by(OrbitToken.created_at.desc())).all()
    folders = db.scalars(select(OrbitFolder).where(OrbitFolder.user_id == user.id).order_by(OrbitFolder.last_seen_at.desc())).all()
    shown, clients = [], set()
    for t in toks:                                           # one line per signed-in app (its newest access token), every personal token
        if t.kind == "access":
            if t.client_id in clients or (t.expires_at and t.expires_at < now() - timedelta(days=90)):
                continue
            clients.add(t.client_id)
        shown.append(t)
    return {"mcp_url": f"{api_base()}/mcp", "api_base": api_base(), "web_base": web_base(), "ai_on": ai.enabled(),
            "tokens": [{"id": t.id, "name": t.name or ("Claude" if t.kind == "access" else ""), "kind": t.kind, "prefix": t.prefix,
                        "created_at": t.created_at, "last_used_at": t.last_used_at, "expires_at": t.expires_at} for t in shown],
            "folders": [{"id": f.id, "path": f.path, "sync": f.sync, "project_id": f.project_id, "sessions": f.sessions,
                         "last_seen_at": f.last_seen_at} for f in folders]}


@router.post("/tokens")
def new_token(b: TokenIn, user: User = Depends(work_user), db: Session = Depends(get_db)):
    from .orbit_connect import issue
    raw, t = issue(db, user, "personal", b.name)
    db.commit()
    return {"id": t.id, "token": raw, "prefix": t.prefix}


@router.delete("/tokens/{tid}")
def revoke_token(tid: int, user: User = Depends(work_user), db: Session = Depends(get_db)):
    t = db.get(OrbitToken, tid)
    if not t or t.user_id != user.id:
        raise HTTPException(404, "Not found")
    t.revoked = True
    if t.client_id:                                           # a signed-in app: all its tokens go, so it has to sign in again
        for r in db.scalars(select(OrbitToken).where(OrbitToken.user_id == user.id, OrbitToken.client_id == t.client_id)):
            r.revoked = True
    db.commit()
    return {"ok": True}


class FolderEdit(BaseModel):
    sync: bool | None = None
    project_id: int | None = None


@router.patch("/folders/{fid}")
def edit_folder(fid: int, b: FolderEdit, user: User = Depends(work_user), db: Session = Depends(get_db)):
    f = db.get(OrbitFolder, fid)
    if not f or f.user_id != user.id:
        raise HTTPException(404, "Not found")
    if b.sync is not None:
        f.sync = b.sync
    if "project_id" in b.model_fields_set:
        if b.project_id:
            core.get_project(db, user, b.project_id, "edit")
        f.project_id = b.project_id or None
    db.commit()
    return {"id": f.id, "sync": f.sync, "project_id": f.project_id}


@router.delete("/folders/{fid}")
def delete_folder(fid: int, user: User = Depends(work_user), db: Session = Depends(get_db)):
    f = db.get(OrbitFolder, fid)
    if not f or f.user_id != user.id:
        raise HTTPException(404, "Not found")
    db.delete(f)
    db.commit()
    return {"ok": True}
