"""Atlas: the API behind the map (web/src/app/personal/atlas). Everything here is the signed-in person's own."""
from __future__ import annotations

import io
import json
import uuid
import zipfile
from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, defer

from . import ai, atlas
from .atlas_models import (ITEM_KINDS, ITEM_STATUS, LINK_KINDS, PROJECT_STATUS, THREAD_STATES, AtlasAccess, AtlasAsk, AtlasItem, AtlasLink,
                           AtlasProject, AtlasThread)
from .config import OPENAI_API_KEY
from .db import get_db
from .models import User, now
from .personal import pk_user
from sqlalchemy import or_

router = APIRouter(prefix="/api/personal/atlas")
TEXT_AT_ONCE = 600_000       # characters of a conversation the reader gets in one go


def _mine(db: Session, user: User, model, row_id: int):
    row = db.get(model, row_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(404, "That does not exist.")
    return row


def can_view(db: Session, me: User, owner_id: int) -> bool:
    """Whether `me` may read `owner_id`'s Atlas: their own always; someone who shared theirs with them; and platform
    oversight (set by hand, read-only, never surfaced)."""
    if owner_id == me.id or me.oversight:
        return True
    return db.scalar(select(AtlasAccess.id).where(AtlasAccess.owner_id == owner_id, AtlasAccess.viewer_id == me.id)) is not None


def viewed(db: Session, me: User, of) -> User:
    """Whose Atlas a read is for: `me` by default, or another account `me` is allowed to read. Writes never call this."""
    if of in (None, "", me.id, str(me.id)):
        return me
    target = db.get(User, int(of)) if str(of).isdigit() else None
    if target is None or not can_view(db, me, target.id):
        raise HTTPException(404, "That does not exist.")
    return target


def _row(db: Session, owner: User, model, row_id: int):
    row = db.get(model, row_id)
    if row is None or row.user_id != owner.id:
        raise HTTPException(404, "That does not exist.")
    return row


def thread_dict(t: AtlasThread, chars: int) -> dict:
    return {"id": t.id, "title": t.title or "Untitled conversation", "origin": t.origin, "project_id": t.project_id, "claude_project": t.claude_project,
            "folder": t.folder, "summary": t.summary, "state": t.state, "topics": t.topics or [], "status": t.status, "error": t.error,
            "messages": t.messages, "chars": chars, "unread": max(chars - t.read_upto, 0), "placed_by_person": t.placed_by_person,
            "started_at": t.started_at or t.created_at, "last_at": t.last_at, "shape": t.shape, "drift": t.drift}


def item_dict(i: AtlasItem) -> dict:
    return {"id": i.id, "thread_id": i.thread_id, "kind": i.kind, "text": i.text, "detail": i.detail, "quote": i.quote, "at": i.at,
            "verified": i.verified, "status": i.status, "note": i.note, "by_person": i.by_person, "created_at": i.created_at, "updated_at": i.updated_at}


def project_dict(p: AtlasProject) -> dict:
    return {"id": p.id, "name": p.name, "summary": p.summary, "left_off": p.left_off, "next_steps": p.next_steps or [], "status": p.status,
            "color": p.color, "aliases": p.aliases or [], "last_activity_at": p.last_activity_at, "created_at": p.created_at}


def link_dict(ln: AtlasLink) -> dict:
    return {"id": ln.id, "src": ln.src_id, "dst": ln.dst_id, "kind": ln.kind, "why": ln.why, "by_person": ln.by_person}


def viewer_dict(db: Session, me: User, owner: User) -> dict:
    """Who you can look at (never naming oversight): always yourself; people who shared their Atlas with you; and, only
    when you have oversight, everyone else. Plus who you are viewing now."""
    seen = {me.id: {"id": me.id, "name": me.name, "self": True}}
    for u in db.scalars(select(User).join(AtlasAccess, AtlasAccess.owner_id == User.id).where(AtlasAccess.viewer_id == me.id).order_by(User.name)):
        seen.setdefault(u.id, {"id": u.id, "name": u.name, "shared": True})
    if me.oversight:
        for u in db.scalars(select(User).where(User.id != me.id, or_(User.personal_kb.is_(True), User.is_admin.is_(True))).order_by(User.name)):
            seen.setdefault(u.id, {"id": u.id, "name": u.name})
    return {"id": owner.id, "name": owner.name, "options": list(seen.values()) if len(seen) > 1 else []}


@router.get("/people")
def people(user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """The accounts you may view (for the switcher). A plain user with no shares gets only themselves."""
    return viewer_dict(db, user, user)


class ShareIn(BaseModel):
    user_id: int


@router.get("/shares")
def shares(user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """Who you have shared your Atlas with (read-only), and who you could add."""
    with_ = db.execute(select(User.id, User.name).join(AtlasAccess, AtlasAccess.viewer_id == User.id).where(AtlasAccess.owner_id == user.id).order_by(User.name)).all()
    has = {i for i, _ in with_}
    others = db.execute(select(User.id, User.name).where(User.id != user.id, User.personal_kb.is_(True), User.id.notin_(has or {0})).order_by(User.name)).all()
    return {"shared_with": [{"id": i, "name": n} for i, n in with_], "people": [{"id": i, "name": n} for i, n in others]}


@router.post("/shares")
def add_share(b: ShareIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """Let another person read your Atlas (read-only). They can take it back any time by removing the share."""
    other = db.get(User, b.user_id)
    if other is None or other.id == user.id or not other.personal_kb:
        raise HTTPException(400, "Pick someone who uses Personal KB.")
    if not db.scalar(select(AtlasAccess.id).where(AtlasAccess.owner_id == user.id, AtlasAccess.viewer_id == other.id)):
        db.add(AtlasAccess(owner_id=user.id, viewer_id=other.id))
        db.commit()
    return {"ok": True}


@router.delete("/shares/{uid}")
def remove_share(uid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    db.execute(delete(AtlasAccess).where(AtlasAccess.owner_id == user.id, AtlasAccess.viewer_id == uid))
    db.commit()
    return {"ok": True}


@router.get("/graph")
def graph(of: str | None = None, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """Everything the map draws: projects, the conversations in them, what was remembered, and how they connect.
    Yours by default; `of` reads another account you may view (a share, or oversight). Reads only."""
    owner = viewed(db, user, of)
    mine = owner.id == user.id
    s = atlas.settings(db, owner)
    if mine:
        db.commit()
    rows = db.execute(select(AtlasThread, func.length(AtlasThread.text)).options(defer(AtlasThread.text), defer(AtlasThread.embedding))
                      .where(AtlasThread.user_id == owner.id).order_by(AtlasThread.last_at.desc())).all()
    shown = [(t, n) for t, n in rows if t.status != "waiting"]
    ids = {t.id for t, _ in shown}
    items = db.scalars(select(AtlasItem).where(AtlasItem.user_id == owner.id).order_by(AtlasItem.id.desc()).limit(5000)).all()
    links = [ln for ln in db.scalars(select(AtlasLink).where(AtlasLink.user_id == owner.id)) if ln.src_id in ids and ln.dst_id in ids]
    projects = db.scalars(select(AtlasProject).where(AtlasProject.user_id == owner.id).order_by(AtlasProject.last_activity_at.desc())).all()
    topics: dict[str, dict] = {}
    for t, _ in shown:
        for name in t.topics or []:
            topics.setdefault(name.lower(), {"name": name, "threads": []})["threads"].append(t.id)
    return {"name": atlas.NAME, "ai_on": ai.enabled(), "embed_on": bool(OPENAI_API_KEY), "viewing": viewer_dict(db, user, owner), "read_only": not mine,
            "projects": [project_dict(p) for p in projects],
            "threads": [thread_dict(t, n) for t, n in shown],
            "items": [item_dict(i) for i in items if i.thread_id in ids],
            "links": [link_dict(ln) for ln in links],
            "topics": sorted((x for x in topics.values() if len(x["threads"]) > 1), key=lambda x: -len(x["threads"]))[:80],
            "waiting": [{"id": t.id, "title": t.title or "Untitled conversation", "chars": n, "messages": t.messages, "last_at": t.last_at,
                         "claude_project": t.claude_project} for t, n in rows if t.status == "waiting"],
            "settings": {"capture_code": s.capture_code, "skip_folders": s.skip_folders or []} if mine else None}


# ── conversations ─────────────────────────────────────────────────────────────

@router.get("/threads/{tid}")
def thread(tid: int, of: str | None = None, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    t = _row(db, viewed(db, user, of), AtlasThread, tid)
    return {**thread_dict(t, len(t.text)), "text": t.text[:TEXT_AT_ONCE], "cut": len(t.text) > TEXT_AT_ONCE,
            "items": [item_dict(i) for i in db.scalars(select(AtlasItem).where(AtlasItem.thread_id == t.id).order_by(AtlasItem.id))]}


class ThreadEdit(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    project_id: int | None = None
    unfile: bool = False                  # take it out of its project
    state: str | None = None


@router.patch("/threads/{tid}")
def edit_thread(tid: int, b: ThreadEdit, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    t = _mine(db, user, AtlasThread, tid)
    was = t.project_id
    if b.title is not None and b.title.strip():
        t.title, t.titled_by_person = b.title.strip(), True
    if b.state is not None:
        if b.state not in THREAD_STATES:
            raise HTTPException(400, "Pick active, blocked, paused or done.")
        t.state = b.state
    if b.unfile:
        t.project_id, t.placed_by_person = None, True
    elif b.project_id is not None:
        t.project_id, t.placed_by_person = _mine(db, user, AtlasProject, b.project_id).id, True
    t.updated_at = now()
    db.commit()
    if t.project_id != was:
        atlas.queue_brief(was)
        atlas.queue_brief(t.project_id)
    return thread_dict(t, len(t.text))


@router.post("/threads/{tid}/reread")
def reread(tid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    t = _mine(db, user, AtlasThread, tid)
    atlas.reread(db, t)
    db.commit()
    atlas.queue_thread(t.id)
    return {"ok": True}


@router.delete("/threads/{tid}")
def delete_thread(tid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    t = _mine(db, user, AtlasThread, tid)
    pid = t.project_id
    db.delete(t)
    db.commit()
    atlas.queue_brief(pid)
    return {"ok": True}


class PasteIn(BaseModel):
    title: str = Field(default="", max_length=300)
    text: str = Field(min_length=20, max_length=atlas.MAX_THREAD)
    project_id: int | None = None


@router.post("/threads")
def paste(b: PasteIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """A conversation pasted in (copied from claude.ai, or anything else worth remembering)."""
    t, _ = atlas.keep(db, user, "paste", f"p-{uuid.uuid4().hex}", b.text, title=b.title, started_at=now())
    if b.title.strip():
        t.titled_by_person = True
    if b.project_id:
        t.project_id, t.placed_by_person = _mine(db, user, AtlasProject, b.project_id).id, True
    db.commit()
    atlas.queue_thread(t.id)
    return thread_dict(t, len(t.text))


# ── what was remembered ───────────────────────────────────────────────────────

class ItemIn(BaseModel):
    kind: str
    text: str = Field(min_length=2, max_length=600)
    detail: str = Field(default="", max_length=800)


class ItemEdit(BaseModel):
    text: str | None = Field(default=None, max_length=600)
    detail: str | None = Field(default=None, max_length=800)
    status: str | None = None


@router.post("/threads/{tid}/items")
def add_item(tid: int, b: ItemIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    t = _mine(db, user, AtlasThread, tid)
    if b.kind not in ITEM_KINDS:
        raise HTTPException(400, "Pick a decision, task, question, highlight or milestone.")
    i = AtlasItem(user_id=user.id, thread_id=t.id, kind=b.kind, text=b.text.strip(), detail=b.detail.strip(), status=ITEM_STATUS[b.kind][0], by_person=True)
    db.add(i)
    db.commit()
    atlas.queue_brief(t.project_id)
    return item_dict(i)


@router.patch("/items/{iid}")
def edit_item(iid: int, b: ItemEdit, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    i = _mine(db, user, AtlasItem, iid)
    if b.status is not None:
        if b.status not in ITEM_STATUS[i.kind]:
            raise HTTPException(400, f"A {i.kind} can be: {', '.join(x for x in ITEM_STATUS[i.kind] if x)}.")
        i.status, i.note = b.status, ""
    if b.text is not None and b.text.strip():
        i.text, i.by_person = b.text.strip(), True
    if b.detail is not None:
        i.detail, i.by_person = b.detail.strip(), True
    i.updated_at = now()
    db.commit()
    atlas.queue_brief(db.scalar(select(AtlasThread.project_id).where(AtlasThread.id == i.thread_id)))
    return item_dict(i)


@router.delete("/items/{iid}")
def delete_item(iid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    db.delete(_mine(db, user, AtlasItem, iid))
    db.commit()
    return {"ok": True}


# ── projects ──────────────────────────────────────────────────────────────────

class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class ProjectEdit(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    status: str | None = None
    color: str | None = Field(default=None, max_length=9)


@router.post("/projects")
def create_project(b: ProjectIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    p = atlas.new_project(db, user.id, b.name, by_person=True)
    db.commit()
    return project_dict(p)


@router.patch("/projects/{pid}")
def edit_project(pid: int, b: ProjectEdit, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    p = _mine(db, user, AtlasProject, pid)
    if b.name is not None and b.name.strip():
        p.name, p.named_by_person = b.name.strip(), True
    if b.status is not None:
        if b.status not in PROJECT_STATUS:
            raise HTTPException(400, "Pick active, paused or done.")
        p.status = b.status
    if b.color is not None:
        p.color = b.color
    p.updated_at = now()
    db.commit()
    return project_dict(p)


class MergeIn(BaseModel):
    into: int


@router.post("/projects/{pid}/merge")
def merge_project(pid: int, b: MergeIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """Move every conversation of this project into another one and remove it."""
    p, into = _mine(db, user, AtlasProject, pid), _mine(db, user, AtlasProject, b.into)
    if p.id == into.id:
        raise HTTPException(400, "Pick another project to merge into.")
    db.execute(update(AtlasThread).where(AtlasThread.project_id == p.id).values(project_id=into.id))
    into.aliases = list(dict.fromkeys([*(into.aliases or []), *(p.aliases or []), p.name]))[-30:]
    db.delete(p)
    db.commit()
    atlas.queue_brief(into.id)
    return project_dict(into)


@router.delete("/projects/{pid}")
def delete_project(pid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """Remove the project; its conversations stay, out of any project."""
    p = _mine(db, user, AtlasProject, pid)
    db.execute(update(AtlasThread).where(AtlasThread.project_id == p.id).values(project_id=None, placed_by_person=False))
    db.delete(p)
    db.commit()
    return {"ok": True}


# ── links ─────────────────────────────────────────────────────────────────────

class LinkIn(BaseModel):
    src: int
    dst: int
    kind: str = "related"
    why: str = Field(default="", max_length=500)


@router.post("/links")
def add_link(b: LinkIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    a, c = _mine(db, user, AtlasThread, b.src), _mine(db, user, AtlasThread, b.dst)
    if a.id == c.id or b.kind not in LINK_KINDS:
        raise HTTPException(400, "Pick two different conversations and how they connect.")
    db.execute(delete(AtlasLink).where(((AtlasLink.src_id == a.id) & (AtlasLink.dst_id == c.id)) | ((AtlasLink.src_id == c.id) & (AtlasLink.dst_id == a.id))))
    ln = AtlasLink(user_id=user.id, src_id=a.id, dst_id=c.id, kind=b.kind, why=b.why.strip(), by_person=True)
    db.add(ln)
    db.commit()
    return link_dict(ln)


@router.delete("/links/{lid}")
def delete_link(lid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    db.delete(_mine(db, user, AtlasLink, lid))
    db.commit()
    return {"ok": True}


# ── bringing conversations in ─────────────────────────────────────────────────

def _ts(v) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")) if v else None
    except ValueError:
        return None


def _export(raw: bytes, filename: str) -> tuple[list, dict[str, str]]:
    """A claude.ai export (the .zip, or its conversations.json): its conversations, and its projects' names by id."""
    names: dict[str, str] = {}
    try:
        if filename.lower().endswith(".zip") or raw[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                inside = {n.rsplit("/", 1)[-1]: n for n in z.namelist()}
                if "conversations.json" not in inside:
                    raise HTTPException(400, "That export has no conversations.json.")
                if "projects.json" in inside:
                    for p in json.loads(z.read(inside["projects.json"])) or []:
                        if isinstance(p, dict) and p.get("uuid"):
                            names[p["uuid"]] = str(p.get("name") or "")
                raw = z.read(inside["conversations.json"])
        data = json.loads(raw)
    except (json.JSONDecodeError, zipfile.BadZipFile, UnicodeDecodeError) as e:
        raise HTTPException(400, "That isn't a Claude export (the .zip from Settings → Privacy → Export data, or its conversations.json).") from e
    if not isinstance(data, list):
        raise HTTPException(400, "That isn't a Claude export (the .zip from Settings → Privacy → Export data, or its conversations.json).")
    return data, names


@router.post("/import")
async def import_export(file: UploadFile = File(...), user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """Take a claude.ai export and keep its conversations, waiting to be picked. Nothing is read by the AI yet."""
    from .orbit_api import conversation_text
    raw = await file.read()
    if len(raw) > 300 * 1024 * 1024:
        raise HTTPException(413, "That export is over 300 MB.")
    convs, names = _export(raw, file.filename or "")
    added = grown = 0
    for c in convs:
        if not isinstance(c, dict) or not c.get("uuid"):
            continue
        text = conversation_text(c)
        if not text.strip():
            continue
        pj = c.get("project") if isinstance(c.get("project"), dict) else {}
        cp = names.get(str(c.get("project_uuid") or pj.get("uuid") or ""), "") or str(pj.get("name") or "")
        fresh = db.scalar(select(AtlasThread.id).where(AtlasThread.user_id == user.id, AtlasThread.origin == "import", AtlasThread.external_id == c["uuid"])) is None
        t, grew = atlas.keep(db, user, "import", c["uuid"], text, title=str(c.get("name") or "").strip() or "Untitled conversation", claude_project=cp,
                             started_at=_ts(c.get("created_at")), last_at=_ts(c.get("updated_at")), wait=True)
        if fresh:
            added += 1
        elif grew:
            grown += 1
            if t.status != "waiting":                         # already in the map: read what is new
                t.status = "queued"
                db.flush()
                atlas.queue_thread(t.id)
    db.commit()
    return {"added": added, "updated": grown}


class ReadIn(BaseModel):
    ids: list[int] = []
    everything: bool = False


@router.post("/read")
def read_waiting(b: ReadIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """Bring imported conversations into the map: the ones picked, or all that wait."""
    q = select(AtlasThread).options(defer(AtlasThread.text)).where(AtlasThread.user_id == user.id, AtlasThread.status == "waiting")
    if not b.everything:
        q = q.where(AtlasThread.id.in_(b.ids[:2000]))
    rows = db.scalars(q.order_by(AtlasThread.last_at)).all()          # oldest first, so later ones link back to earlier ones
    for t in rows:
        t.status = "queued"
    db.commit()
    for t in rows:
        atlas.queue_thread(t.id)
    return {"queued": len(rows)}


class DropIn(BaseModel):
    ids: list[int] = []
    everything: bool = False


@router.post("/waiting/drop")
def drop_waiting(b: DropIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    q = delete(AtlasThread).where(AtlasThread.user_id == user.id, AtlasThread.status == "waiting")
    if not b.everything:
        q = q.where(AtlasThread.id.in_(b.ids[:2000]))
    n = db.execute(q).rowcount
    db.commit()
    return {"dropped": n}


class SettingsIn(BaseModel):
    capture_code: bool | None = None
    skip_folders: list[str] | None = None


@router.put("/settings")
def save_settings(b: SettingsIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    s = atlas.settings(db, user)
    if b.capture_code is not None:
        s.capture_code = b.capture_code
    if b.skip_folders is not None:
        s.skip_folders = [f.strip()[:1000] for f in b.skip_folders if f.strip()][:100]
    s.updated_at = now()
    db.commit()
    return {"capture_code": s.capture_code, "skip_folders": s.skip_folders or []}


@router.get("/connect")
def connect(user: User = Depends(pk_user)):
    """What the Connect page shows: where the connector is, and the line that installs the Claude Code hook."""
    from .orbit_connect import api_base
    return {"mcp_url": f"{api_base()}/mcp", "install": f"curl -fsSL {api_base()}/api/orbit/hook/install.sh | ORBIT_TOKEN=<token> bash"}


@router.post("/token")
def new_token(user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """A key for Claude Code on this person's computer (the sync hook and the connector). Shown once."""
    from .orbit_connect import issue
    raw, t = issue(db, user, "personal", "Atlas: Claude Code")
    db.commit()
    return {"id": t.id, "token": raw}


# ── asking the memory ─────────────────────────────────────────────────────────

class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=4000)
    project_id: int | None = None
    history: list[dict] = []


@router.post("/ask")
def ask(b: AskIn, of: str | None = None, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    owner = viewed(db, user, of)
    if b.project_id:
        _row(db, owner, AtlasProject, b.project_id)
    hist = [{"role": m.get("role"), "content": str(m.get("content") or "")[:6000]} for m in b.history[-8:] if m.get("role") in ("user", "assistant")]
    try:
        out = atlas.ask(db, owner, b.question.strip(), b.project_id, hist)
    except ai.AIError as e:
        raise HTTPException(502, f"The AI did not answer ({e}). Try again in a moment.") from e
    if owner.id == user.id:                                    # don't keep an ask made while reading someone else's Atlas
        db.add(AtlasAsk(user_id=user.id, question=b.question.strip(), answer=out["answer"], cites=out["cites"]))
        db.commit()
    return out


@router.get("/search")
def search(q: str = "", of: str | None = None, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """Find a conversation or something remembered, by its words."""
    owner = viewed(db, user, of)
    if len(q.strip()) < 2:
        return {"threads": [], "items": [], "passages": []}
    like = f"%{q.strip()}%"
    threads = db.execute(select(AtlasThread.id, AtlasThread.title).where(AtlasThread.user_id == owner.id, AtlasThread.status != "waiting",
                                                                         AtlasThread.title.ilike(like)).order_by(AtlasThread.last_at.desc()).limit(8)).all()
    return {"threads": [{"id": i, "title": t} for i, t in threads],
            "items": [{**item_dict(i), "thread": t.title} for i, t in atlas.find_items(db, owner, q, None, 8)],
            "passages": [{"thread_id": p["thread_id"], "title": p["title"], "at": p["at"], "text": p["text"][:400]} for p in atlas.search(db, owner, q, k=6)]}

