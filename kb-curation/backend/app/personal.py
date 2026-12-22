"""Personal KB: knowledge bases ("projects") of files and notes, for one person or a small team.

A project has one owner and any number of members, each with two switches: add files, and see the team's chats. The
owner can make it public, so anyone signed in can read and ask it. A person uploads files (PDF, Word, PowerPoint, Excel, text) and writes notes. Each one is read, cut into passages and
indexed. The chat answers a question from the sources the person picked, with a hybrid search: keyword ranking (BM25)
and meaning (embeddings), merged with reciprocal rank fusion, then an answer written only from those passages, with
citations. Every route checks `access()` first: someone who is not in a project, admins included, gets 404 as if it
did not exist.
"""
from __future__ import annotations

import math
import queue
import re
import shutil
import subprocess
import threading
import time
from datetime import timedelta
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx
import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import Session

from . import ai, pk_sources
from .config import DATA_DIR, OPENAI_API_KEY, PERSONAL_EMBED_MODEL, PERSONAL_MAX_FILE_MB
from .db import SessionLocal, get_db
from .models import PkChat, PkChunk, PkMember, PkMessage, PkProject, PkSource, User, now
from .users import current_user

router = APIRouter(prefix="/api/personal")

MAX_SOURCES = 300
MAX_TEXT = 2_000_000              # characters kept from one source
CHUNK, OVERLAP = 1100, 150
TOP_K = 8
MAX_UNZIPPED = 150 * 1024 * 1024  # one part of a .pptx or .xlsx, unpacked: beyond this it is refused, not read
TEXT_TYPES = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".rtf", ".xml", ".yaml", ".yml"}
TYPES = {".pdf", ".docx", ".pptx", ".xlsx", ".html", ".htm"} | TEXT_TYPES | pk_sources.IMAGE_TYPES
REFRESH_EVERY = timedelta(hours=24)   # web sources are read again this often, and re-indexed only when the page changed


class PkError(Exception):
    pass


# ── reading a file ────────────────────────────────────────────────────────────

def _xml_text(data: bytes, tag: str) -> list[str]:
    from lxml import etree
    root = etree.fromstring(data)
    return [t for t in ("".join(e.itertext()) for e in root.iter() if etree.QName(e).localname == tag) if t.strip()]


def _member(z: zipfile.ZipFile, name: str) -> bytes:
    """One file out of an Office document, refused when it unpacks to something huge (a zip bomb)."""
    if z.getinfo(name).file_size > MAX_UNZIPPED:
        raise PkError("The file is too large to read once unpacked.")
    return z.read(name)


def read_file(path: Path, name: str, progress: "pk_sources.Progress | None" = None, used_ocr: list | None = None) -> str:
    """The text of an uploaded file. Raises PkError with a sentence the person can act on. A scanned PDF or a picture
    is read with OCR (used_ocr gets True appended)."""
    ext = Path(name).suffix.lower()
    try:
        if ext == ".pdf":
            if progress:
                progress("Reading the PDF", 0, 1)
            r = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"], capture_output=True, timeout=180)
            if r.returncode != 0:
                raise PkError("The PDF could not be read. It may be damaged or password protected.")
            text = r.stdout.decode("utf-8", "replace")
            pages = max(text.count("\x0c"), 1)
            if len(text.strip()) < 40 * pages:                # little or no text per page: pictures of pages, read them
                scanned = pk_sources.ocr_pdf(path, progress)
                if used_ocr is not None:
                    used_ocr.append(True)
                if len(scanned.strip()) < 20:
                    raise PkError("No text could be read in this PDF, even from the pictures of its pages.")
                return scanned
            return text
        if ext in pk_sources.IMAGE_TYPES:
            text = pk_sources.ocr_image(path, progress)
            if used_ocr is not None:
                used_ocr.append(True)
            if len(text.strip()) < 3:
                raise PkError("No text could be read in this picture.")
            return text
        if ext == ".docx":
            from docx import Document
            doc = Document(str(path))
            parts = [p.text for p in doc.paragraphs]
            for t in doc.tables:
                parts += [" | ".join(c.text.strip() for c in row.cells) for row in t.rows]
            return "\n".join(parts)
        if ext == ".pptx":
            with zipfile.ZipFile(path) as z:
                slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))
                return "\n\n".join(f"Slide {i}\n" + "\n".join(_xml_text(_member(z, n), "t")) for i, n in enumerate(slides, 1))
        if ext == ".xlsx":
            with zipfile.ZipFile(path) as z:
                shared = _xml_text(_member(z, "xl/sharedStrings.xml"), "si") if "xl/sharedStrings.xml" in z.namelist() else []
                from lxml import etree
                out = []
                for n in sorted(x for x in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", x)):
                    rows = []
                    for row in etree.fromstring(_member(z, n)).iter("{*}row"):
                        cells = []
                        for c in row.iter("{*}c"):
                            v = c.find("{*}v")
                            val = "".join(c.itertext()) if v is None else v.text or ""
                            cells.append(shared[int(val)] if c.get("t") == "s" and val.isdigit() and int(val) < len(shared) else val)
                        if any(x.strip() for x in cells):
                            rows.append(" | ".join(cells))
                    out.append("\n".join(rows))
                return "\n\n".join(out)
        if ext in (".html", ".htm"):
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(path.read_bytes(), "lxml")
            for t in soup(["script", "style", "noscript"]):
                t.decompose()
            return soup.get_text("\n")
        if ext in TEXT_TYPES:
            return path.read_bytes().decode("utf-8", "replace")
    except PkError:
        raise
    except pk_sources.FetchError as e:
        raise PkError(str(e)) from e
    except Exception as e:                                    # noqa: BLE001  a damaged file of any type
        raise PkError(f"The file could not be read ({type(e).__name__}).") from e
    raise PkError(f"{ext or 'This type of file'} is not supported. Use PDF, Word, PowerPoint, Excel, HTML, a text file or a picture.")


def read_link(db: Session, s: PkSource, progress: "pk_sources.Progress") -> bool:
    """Read a web source from its link into s.text (and its title, if it had none). False when the page has not changed
    since the last read, so the passages can stay."""
    progress("Fetching the page", 0, 1)
    try:
        body, ctype, final = pk_sources.fetch(pk_sources.export_url(s.url or ""))
    except pk_sources.FetchError as e:
        raise PkError(str(e)) from e
    ocr: list = []
    if ctype == "application/pdf" or final.lower().endswith(".pdf") or body[:5] == b"%PDF-":
        tmp = DATA_DIR / "personal" / "projects" / str(s.project_id) / f"{s.id}.pdf"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(body)
        s.stored, s.mime = str(tmp.relative_to(DATA_DIR)), "application/pdf"
        text, title = read_file(tmp, "page.pdf", progress, ocr), ""
    elif "html" in ctype or body.lstrip()[:15].lower().startswith((b"<!doctype", b"<html")):
        title, text = pk_sources.page_text(body, final)
    elif ctype.startswith("text/") or ctype in ("application/json", "application/xml", "text/csv"):
        title, text = "", body.decode("utf-8", "replace")
    else:
        raise PkError(f"That link is a {ctype or 'file'} that can't be read here. Download it and upload the file instead.")
    text = tidy(text)
    s.checked_at, s.size, s.ocr = now(), len(body), bool(ocr)
    if title and (not s.title or s.title == s.url):
        s.title = title
    h = pk_sources.text_hash(text)
    if h == s.content_hash and s.chunks:
        return False
    s.text, s.content_hash = text, h
    return True


def tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").replace("\x0c", "\n\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:MAX_TEXT]


def split(text: str) -> list[str]:
    """Passages of about CHUNK characters that end at a paragraph, line or sentence where one is near, each starting
    a little before the last one ended."""
    out, i, n = [], 0, len(text)
    while i < n:
        end = min(n, i + CHUNK)
        if end < n:
            cut = max(text.rfind("\n\n", i + CHUNK // 2, end), text.rfind("\n", i + CHUNK * 2 // 3, end), text.rfind(". ", i + CHUNK * 2 // 3, end) + 1)
            if cut > i:
                end = cut
        piece = text[i:end].strip()
        if piece:
            out.append(piece)
        if end >= n:
            break
        i = max(end - OVERLAP, i + 1)
    return out


# ── indexing ──────────────────────────────────────────────────────────────────

def embed(texts: list[str]) -> list[np.ndarray] | None:
    """Embeddings for these texts, or None when the AI is off or does not answer (the search then uses keywords only)."""
    if not OPENAI_API_KEY or not texts:
        return None
    out: list[np.ndarray] = []
    try:
        for i in range(0, len(texts), 64):
            started = time.monotonic()
            r = httpx.post("https://api.openai.com/v1/embeddings", timeout=120, headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
                           json={"model": PERSONAL_EMBED_MODEL, "input": [t[:8000] for t in texts[i:i + 64]]})
            r.raise_for_status()
            ai.record_embedding(PERSONAL_EMBED_MODEL, r.json().get("usage"), started)
            out += [np.asarray(d["embedding"], dtype=np.float32) for d in sorted(r.json()["data"], key=lambda d: d["index"])]
    except (httpx.HTTPError, KeyError, ValueError):
        return None
    return out


def index(db: Session, s: PkSource, progress: "pk_sources.Progress | None" = None) -> None:
    """Cut the source's text into passages and store them, replacing what was there."""
    db.execute(delete(PkChunk).where(PkChunk.source_id == s.id))
    pieces = split(s.text)
    if progress:
        progress("Indexing passages", 0, len(pieces))
    vecs = embed([f"{s.title}\n{p}" for p in pieces])
    for i, p in enumerate(pieces):
        db.add(PkChunk(source_id=s.id, project_id=s.project_id, user_id=s.user_id, position=i, text=p, embedding=vecs[i].tobytes() if vecs else None))
    s.chunks, s.embedded, s.status, s.error, s.updated_at, s.progress = len(pieces), bool(vecs), "ready", None, now(), {}
    db.commit()


def process(source_id: int) -> None:
    """Read and index one source, in the background. A failure is written on the source for the person to see."""
    db = SessionLocal()
    try:
        s = db.get(PkSource, source_id)
        if s is None:
            return

        def progress(stage: str, done: int, total: int) -> None:   # shown on the source while it's read ("Reading scanned pages 3 of 12")
            s.progress = {"stage": stage, "done": done, "total": total}
            db.commit()

        try:
            changed = True
            if s.kind == "file":
                ocr: list = []
                s.text = tidy(read_file(DATA_DIR / s.stored, s.filename or s.title, progress, ocr))
                s.ocr = bool(ocr)
            elif s.kind == "web":
                changed = read_link(db, s, progress)
            if not s.text.strip():
                raise PkError("There is no text in it.")
            if not changed:                                   # the page is as it was: keep the passages
                s.status, s.error, s.progress = "ready", None, {}
                db.commit()
                return
            index(db, s, progress)
            if (summary := pk_sources.summarize(s.title, s.text)):
                s.summary = summary
                db.commit()
        except PkError as e:
            db.rollback()
            s = db.get(PkSource, source_id)
            if s is not None:
                s.error, s.progress = str(e), {}
                if s.kind == "web" and s.chunks:              # a page that was read before keeps working; the error says why it's stale
                    s.status, s.checked_at = "ready", now()
                else:
                    s.status = "error"
                db.commit()
    except Exception as e:                                    # noqa: BLE001  never leave a source stuck on "indexing"
        db.rollback()
        s = db.get(PkSource, source_id)
        if s is not None:
            s.status, s.error, s.progress = "error", f"Indexing stopped ({type(e).__name__}).", {}
            db.commit()
    finally:
        db.close()


# One worker reads and indexes sources, one at a time. Two runs on the same source can then never overlap (which left
# old passages behind), and a burst of uploads holds one database connection, not one each.
_queue: "queue.Queue[int]" = queue.Queue()
_waiting: set[int] = set()
_lock = threading.Lock()


def start(source_id: int) -> None:
    with _lock:
        if source_id in _waiting:                             # already queued: that run will read the latest text
            return
        _waiting.add(source_id)
    _queue.put(source_id)


def _worker() -> None:
    while True:
        sid = _queue.get()
        with _lock:
            _waiting.discard(sid)                             # a save from here on queues it again
        try:
            process(sid)
        except Exception:                                     # noqa: BLE001  process records its own failures; never let the worker die
            pass


def refresh_due() -> int:
    """Queue every web source not read in REFRESH_EVERY. Returns how many."""
    with SessionLocal() as db:
        due = list(db.scalars(select(PkSource.id).where(PkSource.kind == "web", PkSource.status != "indexing",
                                                         or_(PkSource.checked_at.is_(None), PkSource.checked_at < now() - REFRESH_EVERY))))
    for sid in due:
        start(sid)
    return len(due)


def _refresher() -> None:
    while True:
        time.sleep(3600)
        try:
            refresh_due()
        except Exception:                                     # noqa: BLE001  try again next hour
            pass


def start_background() -> None:
    """Start the worker, queue again whatever a restart interrupted, and keep web sources up to date."""
    with SessionLocal() as db:
        stuck = list(db.scalars(select(PkSource.id).where(PkSource.status == "indexing").order_by(PkSource.id)))
    threading.Thread(target=_worker, daemon=True).start()
    threading.Thread(target=_refresher, name="pk-web-refresh", daemon=True).start()
    for sid in stuck:
        start(sid)


def forget_user(user_id: int) -> None:
    """Remove a deleted person's uploaded files (their rows go with the user). Replaced by forget_projects: files now
    live under their project, not their person."""
    shutil.rmtree(DATA_DIR / "personal" / str(user_id), ignore_errors=True)


def forget_projects(ids: list[int]) -> None:
    """Remove deleted projects' uploaded files (their rows go with the project)."""
    for pid in ids:
        shutil.rmtree(DATA_DIR / "personal" / "projects" / str(pid), ignore_errors=True)


# ── hybrid search ─────────────────────────────────────────────────────────────

WORD = re.compile(r"[a-z0-9]+(?:['’][a-z]+)?")
STOP = set("a an and are as at be but by for from has have how i in is it its of on or that the their this to was what when where which who will with you your".split())


def words(text: str) -> list[str]:
    return [w for w in WORD.findall(text.lower()) if w not in STOP and len(w) > 1]


def search(db: Session, project_ids: list[int], question: str, source_ids: list[int] | None, k: int = TOP_K) -> list[dict]:
    """The passages that best answer the question, from these projects' chosen sources, each with who added it and
    the project's name. Two rankings, one by keywords (BM25) and one by meaning (cosine over embeddings), merged by
    reciprocal rank fusion."""
    q = (select(PkChunk, PkSource.title, User.name, PkProject.name).join(PkSource, PkSource.id == PkChunk.source_id)
         .join(User, User.id == PkSource.user_id).join(PkProject, PkProject.id == PkSource.project_id)
         .where(PkChunk.project_id.in_(project_ids), PkSource.project_id == PkChunk.project_id))
    if source_ids:
        q = q.where(PkChunk.source_id.in_(source_ids))
    rows = db.execute(q).all()
    if not rows:
        return []
    docs = [words(f"{title} {c.text}") for c, title, _, _ in rows]
    qw = words(question)
    n = len(docs)
    avg = sum(len(d) for d in docs) / n or 1
    df = Counter(w for d in docs for w in set(d))
    bm = []
    for d in docs:
        tf = Counter(d)
        bm.append(sum(math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5)) * tf[w] * 2.2 / (tf[w] + 1.2 * (0.25 + 0.75 * len(d) / avg)) for w in qw if w in tf))
    ranks: list[list[int]] = [[i for i in sorted(range(n), key=lambda i: -bm[i]) if bm[i] > 0][:40]]
    have = [i for i, (c, *_) in enumerate(rows) if c.embedding]
    qv = embed([question]) if have else None
    if qv:
        dim = qv[0].shape[0] * 4                              # passages embedded with another model are left to the keyword ranking
        have = [i for i in have if len(rows[i][0].embedding) == dim]
    if qv and have:
        m = np.vstack([np.frombuffer(rows[i][0].embedding, dtype=np.float32) for i in have])
        sims = (m @ qv[0]) / (np.linalg.norm(m, axis=1) * np.linalg.norm(qv[0]) + 1e-9)
        ranks.append([have[j] for j in np.argsort(-sims)[:40] if sims[j] > 0.15])
    score: Counter = Counter()
    for r in ranks:
        for pos, i in enumerate(r):
            score[i] += 1 / (60 + pos)
    best = [i for i, _ in score.most_common(k)]
    return [{"source_id": rows[i][0].source_id, "title": rows[i][1], "position": rows[i][0].position, "text": rows[i][0].text,
             "by": rows[i][2], "project": rows[i][3]} for i in best]


SYSTEM = ("You answer questions from a person's own private documents and notes. Use only the numbered passages you are given. "
          "After each fact, cite the passage it came from as [1], [2]. If the passages do not answer the question, say plainly that "
          "the selected sources do not cover it, and say what they do cover if that helps. Do not use outside knowledge and do not guess. "
          "Be direct and concise. Use short paragraphs or a list when it reads better. Answer in the language of the question.")


def answer(question: str, passages: list[dict], history: list[dict]) -> str:
    if not passages:
        return "I could not find anything about that in the selected sources."
    if not ai.enabled():
        return "The AI is off on this server, so here are the passages that match best:\n\n" + "\n\n".join(
            f"[{i}] {p['title']} (added by {p['by']}, {p['project']})\n{p['text'][:500]}" for i, p in enumerate(passages[:4], 1))
    ctx = "\n\n".join(f"[{i}] From “{p['title']}” (added by {p['by']}, {p['project']}):\n{p['text']}" for i, p in enumerate(passages, 1))
    msgs = [*history[-6:], {"role": "user", "content": f"Passages:\n\n{ctx}\n\nQuestion: {question}"}]
    try:
        return ai.ask(SYSTEM, msgs, kind="personal", max_tokens=4000, timeout=120, temperature=0.1)
    except ai.AIError as e:
        raise PkError(f"The AI did not answer ({e}). Try again in a moment.") from e


# ── projects: who is in what, and what they may do ────────────────────────────

def pk_user(user: User = Depends(current_user)) -> User:
    """The signed-in user, if Personal KB is on for them (admins always). Every route here depends on this."""
    if not (user.is_admin or user.personal_kb):
        raise HTTPException(403, "Personal KB is not turned on for your account.")
    return user


def can_create(user: User) -> bool:
    return user.is_admin or user.pk_can_create


@dataclass
class Access:
    project: PkProject
    role: Literal["owner", "member", "visitor"]
    can_upload: bool
    can_see_chats: bool


def access(db: Session, user: User, pid: int) -> Access:
    """What this person may do in the project. Not in it and not public: 404, as if it did not exist (admins too)."""
    p = db.get(PkProject, pid)
    if p is not None:
        if p.owner_id == user.id:
            return Access(p, "owner", True, True)
        m = db.scalar(select(PkMember).where(PkMember.project_id == pid, PkMember.user_id == user.id))
        if m is not None:
            return Access(p, "member", m.can_upload, m.can_see_chats)
        if p.is_public:
            return Access(p, "visitor", False, False)
    raise HTTPException(404, "That project does not exist.")


def owner_only(a: Access) -> None:
    if a.role != "owner":
        raise HTTPException(403, "Only the project's owner can do that.")


def project_dict(db: Session, p: PkProject, a: Access) -> dict:
    owner = db.get(User, p.owner_id)
    members = db.scalar(select(func.count()).select_from(PkMember).where(PkMember.project_id == p.id)) or 0
    files = db.scalar(select(func.count()).select_from(PkSource).where(PkSource.project_id == p.id)) or 0
    # Team KB searches every project a dev team member owns or is in: everyone in it should be told
    team_can_ask = bool(owner and owner.team_role) or db.scalar(select(func.count()).select_from(PkMember).join(User, User.id == PkMember.user_id)
                                                                 .where(PkMember.project_id == p.id, User.team_role.is_not(None))) > 0
    return {"id": p.id, "name": p.name, "description": p.description, "is_public": p.is_public,
            "owner": {"id": p.owner_id, "name": owner.name if owner else ""}, "role": a.role, "can_upload": a.can_upload,
            "can_see_chats": a.can_see_chats, "members": members + 1, "files": files, "updated_at": p.updated_at, "team_can_ask": team_can_ask,
            "instructions": (p.instructions or "") if a.role != "visitor" else ""}


class MemberIn(BaseModel):
    user_id: int
    can_upload: bool = False
    can_see_chats: bool = False


class ProjectIn(BaseModel):
    name: str
    description: str = ""
    instructions: str = ""
    is_public: bool = False
    members: list[MemberIn] = []


class ProjectPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    instructions: str | None = None
    is_public: bool | None = None


def check_members(db: Session, owner_id: int, members: list[MemberIn], already: set[int] = frozenset()) -> None:
    """400 naming the problem, before anything is written: someone twice, the owner, an unknown id, Personal KB off.
    People `already` in the project are not checked for Personal KB: an admin turning it off must not lock the team."""
    ids = [m.user_id for m in members]
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "The same person is in the list twice.")
    if owner_id in ids:
        raise HTTPException(400, "The owner is already in the project. Don't add them as a member.")
    found = {u.id: u for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}
    for i in ids:
        u = found.get(i)
        if u is None:
            raise HTTPException(400, "One of the people picked does not have an account.")
        if i not in already and not (u.is_admin or u.personal_kb):
            raise HTTPException(400, f"{u.name} does not have Personal KB turned on.")


def team(db: Session, pid: int) -> list[dict]:
    rows = db.execute(select(PkMember, User.name).join(User, User.id == PkMember.user_id)
                      .where(PkMember.project_id == pid).order_by(User.name)).all()
    return [{"user_id": m.user_id, "name": name, "can_upload": m.can_upload, "can_see_chats": m.can_see_chats, "added_at": m.added_at}
            for m, name in rows]


@router.get("/projects")
def projects(user: User = Depends(pk_user), db: Session = Depends(get_db)):
    mine = db.scalars(select(PkProject).where(or_(PkProject.owner_id == user.id, PkProject.id.in_(
        select(PkMember.project_id).where(PkMember.user_id == user.id)))).order_by(PkProject.updated_at.desc(), PkProject.id.desc()))
    out = []
    for p in mine:
        d = project_dict(db, p, access(db, user, p.id))
        d["people"] = [d["owner"], *({"id": m["user_id"], "name": m["name"]} for m in team(db, p.id))]   # for the card's faces; never on /public
        out.append(d)
    return {"projects": out, "can_create": can_create(user)}


@router.post("/projects")
def create_project(b: ProjectIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    if not can_create(user):
        raise HTTPException(403, "You can't create projects. Ask an admin to turn it on.")
    name = b.name.strip()[:200]
    if not name:
        raise HTTPException(400, "Give the project a name.")
    check_members(db, user.id, b.members)
    p = PkProject(name=name, description=b.description.strip()[:2000], owner_id=user.id, is_public=b.is_public,
                  instructions=b.instructions.strip()[:6000])
    db.add(p)
    db.flush()
    db.add_all(PkMember(project_id=p.id, user_id=m.user_id, can_upload=m.can_upload, can_see_chats=m.can_see_chats) for m in b.members)
    db.commit()
    return project_dict(db, p, access(db, user, p.id))


@router.get("/projects/{pid}")
def project(pid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    a = access(db, user, pid)
    return {**project_dict(db, a.project, a), "team": [] if a.role == "visitor" else team(db, pid)}


@router.patch("/projects/{pid}")
def update_project(pid: int, b: ProjectPatch, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    a = access(db, user, pid)
    owner_only(a)
    p = a.project
    if b.name is not None:
        if not b.name.strip():
            raise HTTPException(400, "Give the project a name.")
        p.name = b.name.strip()[:200]
    if b.description is not None:
        p.description = b.description.strip()[:2000]
    if b.instructions is not None:
        p.instructions = b.instructions.strip()[:6000]
    if b.is_public is not None:
        p.is_public = b.is_public
    p.updated_at = now()
    db.commit()
    return project_dict(db, p, a)


@router.delete("/projects/{pid}")
def delete_project(pid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    owner_only(access(db, user, pid))
    db.execute(delete(PkProject).where(PkProject.id == pid))   # sources, passages, chats and members go with it (cascade)
    db.commit()
    forget_projects([pid])
    return {"ok": True}


@router.put("/projects/{pid}/members")
def set_members(pid: int, b: list[MemberIn], user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """Replace the team. People who stay keep their added date; their switches are updated."""
    owner_only(access(db, user, pid))
    have = {m.user_id: m for m in db.scalars(select(PkMember).where(PkMember.project_id == pid))}
    check_members(db, user.id, b, already=set(have))
    keep = {m.user_id for m in b}
    for uid, m in have.items():
        if uid not in keep:
            db.delete(m)
    for m in b:
        row = have.get(m.user_id) or PkMember(project_id=pid, user_id=m.user_id)
        row.can_upload, row.can_see_chats = m.can_upload, m.can_see_chats
        db.add(row)
    db.commit()
    return project(pid, user, db)


@router.get("/public")
def public(user: User = Depends(pk_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(PkProject).where(PkProject.is_public).order_by(PkProject.updated_at.desc(), PkProject.id.desc()))
    return [project_dict(db, p, access(db, user, p.id)) for p in rows]


@router.get("/people")
def people(user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """Everyone who could be added to a project: Personal KB on (admins always), not the caller."""
    rows = db.scalars(select(User).where(or_(User.is_admin, User.personal_kb), User.id != user.id).order_by(User.name))
    return [{"id": u.id, "name": u.name} for u in rows]


# ── API: sources, chats and questions, inside one project ─────────────────────
# Who may do what: any role lists, opens and asks; adding needs can_upload; changing a source needs the owner, or
# can_upload and having added it; others' chats need can_see_chats (never a visitor's); a chat is deleted by its author.

def source_dict(s: PkSource, me: User, by: str, full: bool = False, chars: int | None = None) -> dict:
    d = {"id": s.id, "kind": s.kind, "title": s.title, "filename": s.filename, "size": s.size, "status": s.status, "error": s.error,
         "chars": len(s.text or "") if chars is None else chars, "chunks": s.chunks, "embedded": s.embedded, "created_at": s.created_at,
         "updated_at": s.updated_at, "added_by": by, "mine": s.user_id == me.id, "url": s.url, "checked_at": s.checked_at,
         "summary": s.summary or "", "tags": s.tags or [], "progress": s.progress or {}, "ocr": bool(s.ocr)}
    if full:
        d["text"] = (s.text or "")[:400_000]
        d["cut"] = len(s.text or "") > 400_000
    return d


def name_of(db: Session, uid: int) -> str:
    return db.scalar(select(User.name).where(User.id == uid)) or ""


def need_upload(a: Access) -> None:
    if not a.can_upload:
        raise HTTPException(403, "You can't add files to this project. Ask its owner.")


def source_in(db: Session, a: Access, sid: int) -> PkSource:
    s = db.get(PkSource, sid)
    if s is None or s.project_id != a.project.id:            # another project's source looks like one that does not exist
        raise HTTPException(404, "That source does not exist.")
    return s


def editable(db: Session, a: Access, user: User, sid: int) -> PkSource:
    s = source_in(db, a, sid)
    if not (a.role == "owner" or (a.can_upload and s.user_id == user.id)):
        raise HTTPException(403, "You can only change files and notes you added.")
    return s


def chat_in(db: Session, a: Access, user: User, cid: int) -> PkChat:
    """A chat this person may read: their own, or a teammate's with See team chats. A visitor's chat is theirs alone."""
    c = db.get(PkChat, cid)
    if c is None or c.project_id != a.project.id or (c.user_id != user.id and (not a.can_see_chats or c.visitor)):
        raise HTTPException(404, "That chat does not exist.")
    return c


@router.get("/projects/{pid}/sources")
def sources(pid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    access(db, user, pid)
    from sqlalchemy.orm import defer
    rows = db.execute(select(PkSource, func.length(PkSource.text), User.name).options(defer(PkSource.text))    # the list is polled: never pull the texts
                      .join(User, User.id == PkSource.user_id).where(PkSource.project_id == pid).order_by(PkSource.updated_at.desc())).all()
    return {"sources": [source_dict(s, user, by, chars=n or 0) for s, n, by in rows], "ai": ai.enabled(), "max_file_mb": PERSONAL_MAX_FILE_MB,
            "types": sorted(TYPES), "bytes": sum(s.size for s, _, _ in rows)}


@router.post("/projects/{pid}/sources/upload")
async def upload(pid: int, request: Request, filename: str, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    need_upload(access(db, user, pid))
    name = Path(filename).name.strip()[:200] or "file"
    ext = Path(name).suffix.lower()
    if ext not in TYPES:
        raise HTTPException(400, f"{ext or 'This type of file'} is not supported. Use PDF, Word (.docx), PowerPoint (.pptx), Excel (.xlsx), HTML, a text file or a picture.")
    if (db.scalar(select(func.count()).select_from(PkSource).where(PkSource.project_id == pid)) or 0) >= MAX_SOURCES:
        raise HTTPException(400, f"A project holds up to {MAX_SOURCES} sources. Delete one first.")
    limit, parts, got = PERSONAL_MAX_FILE_MB * 1024 * 1024, [], 0
    async for piece in request.stream():                      # stop reading at the limit instead of holding a huge body
        got += len(piece)
        if got > limit:
            raise HTTPException(400, f"The file is larger than {PERSONAL_MAX_FILE_MB} MB.")
        parts.append(piece)
    data = b"".join(parts)
    if not data:
        raise HTTPException(400, "The file is empty.")
    s = PkSource(project_id=pid, user_id=user.id, kind="file", title=Path(name).stem[:200] or name, filename=name, size=len(data),
                 mime=request.headers.get("x-file-type", "")[:120], status="indexing")
    db.add(s)
    db.flush()
    folder = DATA_DIR / "personal" / "projects" / str(pid)
    folder.mkdir(parents=True, exist_ok=True)
    s.stored = f"personal/projects/{pid}/{s.id}{ext}"
    (DATA_DIR / s.stored).write_bytes(data)
    db.commit()
    start(s.id)
    return source_dict(s, user, user.name)


class LinkIn(BaseModel):
    url: str
    title: str = ""


@router.post("/projects/{pid}/sources/link")
def add_link(pid: int, b: LinkIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """A web page (or a PDF on the web, or a Google Doc shared by link): read now, and again every day to keep up."""
    need_upload(access(db, user, pid))
    try:
        url = pk_sources.check_url(b.url)
    except pk_sources.FetchError as e:
        raise HTTPException(400, str(e))
    if db.scalar(select(PkSource.id).where(PkSource.project_id == pid, PkSource.kind == "web", PkSource.url == url)):
        raise HTTPException(400, "That link is already in this project.")
    if (db.scalar(select(func.count()).select_from(PkSource).where(PkSource.project_id == pid)) or 0) >= MAX_SOURCES:
        raise HTTPException(400, f"A project holds up to {MAX_SOURCES} sources. Delete one first.")
    s = PkSource(project_id=pid, user_id=user.id, kind="web", url=url, title=b.title.strip()[:200] or url, filename=None,
                 status="indexing", progress={"stage": "Waiting to fetch", "done": 0, "total": 1})
    db.add(s)
    db.commit()
    start(s.id)
    return source_dict(s, user, user.name)


@router.post("/projects/{pid}/sources/{sid}/refresh")
def refresh_link(pid: int, sid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """Read a web source from its link again now (its passages change only if the page did)."""
    s = editable(db, access(db, user, pid), user, sid)
    if s.kind != "web":
        raise HTTPException(400, "Only a web page can be read again from its link.")
    s.status, s.error, s.progress = "indexing", None, {"stage": "Waiting to fetch", "done": 0, "total": 1}
    db.commit()
    start(s.id)
    return source_dict(s, user, name_of(db, s.user_id))


class NoteIn(BaseModel):
    title: str = ""
    content: str = ""


@router.post("/projects/{pid}/sources/note")
def add_note(pid: int, b: NoteIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    need_upload(access(db, user, pid))
    text = tidy(b.content)
    s = PkSource(project_id=pid, user_id=user.id, kind="note", title=b.title.strip()[:200] or "Untitled note", text=text,
                 size=len(text.encode()), status="indexing" if text else "ready")
    db.add(s)
    db.commit()
    if text:
        start(s.id)
    return source_dict(s, user, user.name, full=True)


@router.get("/projects/{pid}/sources/{sid}")
def source(pid: int, sid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    s = source_in(db, access(db, user, pid), sid)
    return source_dict(s, user, name_of(db, s.user_id), full=True)


class SourceIn(BaseModel):
    title: str | None = None
    content: str | None = None
    tags: list[str] | None = None


@router.put("/projects/{pid}/sources/{sid}")
def save_source(pid: int, sid: int, b: SourceIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    s = editable(db, access(db, user, pid), user, sid)
    again = False
    if b.tags is not None:
        s.tags = list(dict.fromkeys(t.strip()[:40] for t in b.tags if t and t.strip()))[:12]
    if b.title is not None and b.title.strip() and b.title.strip() != s.title:
        s.title, again = b.title.strip()[:200], bool(s.text)
    if b.content is not None:
        if s.kind != "note":
            raise HTTPException(400, "Only a note can be edited here. Upload the file again to replace it.")
        text = tidy(b.content)
        if text != s.text:
            s.text, s.size, again = text, len(text.encode()), True
    if again or b.title is not None:                         # tags alone don't count as a change to the source
        s.updated_at = now()
    if again:
        if s.text:
            s.status = "indexing"
        else:
            db.execute(delete(PkChunk).where(PkChunk.source_id == s.id))
            s.chunks, s.status = 0, "ready"
    db.commit()
    if again and s.text:
        start(s.id)
    return source_dict(s, user, name_of(db, s.user_id), full=True)


@router.post("/projects/{pid}/sources/{sid}/reindex")
def reindex(pid: int, sid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    s = editable(db, access(db, user, pid), user, sid)
    s.status, s.error = "indexing", None
    db.commit()
    start(s.id)
    return source_dict(s, user, name_of(db, s.user_id))


@router.delete("/projects/{pid}/sources/{sid}")
def remove_source(pid: int, sid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    s = editable(db, access(db, user, pid), user, sid)
    if s.stored:
        (DATA_DIR / s.stored).unlink(missing_ok=True)
    db.delete(s)
    db.commit()
    return {"ok": True}


@router.get("/projects/{pid}/sources/{sid}/file")
def original(pid: int, sid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    s = source_in(db, access(db, user, pid), sid)
    if not s.stored or not (DATA_DIR / s.stored).exists():
        raise HTTPException(404, "There is no file for this source.")
    return FileResponse(DATA_DIR / s.stored, filename=s.filename or s.title)


def chat_dict(c: PkChat, me: User, by: str) -> dict:
    return {"id": c.id, "title": c.title, "updated_at": c.updated_at, "by": by, "mine": c.user_id == me.id,
            "starred": bool(c.starred) and c.user_id == me.id, "project_id": c.project_id,
            "share_token": c.share_token if c.user_id == me.id else None}


def message_dict(m: PkMessage) -> dict:
    return {"id": m.id, "role": m.role, "content": m.content, "citations": m.citations or [], "source_ids": m.source_ids or [], "meta": m.meta or {},
            "at": m.created_at}


@router.get("/projects/{pid}/chats")
def chats(pid: int, team: bool = False, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """My chats in the project; with team, everyone's (but not visitors'), which needs See team chats."""
    a = access(db, user, pid)
    q = select(PkChat, User.name).join(User, User.id == PkChat.user_id).where(PkChat.project_id == pid)
    if team:
        if not a.can_see_chats:
            raise HTTPException(403, "You can't see the team's chats in this project.")
        q = q.where(or_(PkChat.user_id == user.id, PkChat.visitor.is_(False)))
    else:
        q = q.where(PkChat.user_id == user.id)
    return [chat_dict(c, user, by) for c, by in db.execute(q.order_by(PkChat.updated_at.desc()).limit(100))]


def messages(db: Session, c: PkChat) -> list[dict]:
    return [message_dict(m) for m in db.scalars(select(PkMessage).where(PkMessage.chat_id == c.id).order_by(PkMessage.id))]


@router.get("/projects/{pid}/chats/{cid}")
def chat(pid: int, cid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    c = chat_in(db, access(db, user, pid), user, cid)
    return {**chat_dict(c, user, name_of(db, c.user_id)), "messages": messages(db, c)}


class ChatPatch(BaseModel):
    title: str | None = None
    starred: bool | None = None


@router.patch("/projects/{pid}/chats/{cid}")
def edit_chat(pid: int, cid: int, b: ChatPatch, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """Rename or star one of your own chats."""
    c = chat_in(db, access(db, user, pid), user, cid)
    if c.user_id != user.id:
        raise HTTPException(403, "Only the person who asked can change a chat.")
    if b.title is not None:
        if not b.title.strip():
            raise HTTPException(400, "Give the chat a name.")
        c.title = b.title.strip()[:200]
    if b.starred is not None:
        c.starred = b.starred
    db.commit()
    return chat_dict(c, user, user.name)


def my_project_ids(db: Session, user: User):
    """The projects someone owns or is a member of (not public ones they only visit)."""
    return select(PkProject.id).where(or_(PkProject.owner_id == user.id, PkProject.id.in_(
        select(PkMember.project_id).where(PkMember.user_id == user.id))))


def _with_place(db: Session, rows, user: User) -> list[dict]:
    """Chat dicts with where each one lives: its project, or Team KB."""
    names = dict(db.execute(select(PkProject.id, PkProject.name)).all())
    return [{**chat_dict(c, user, user.name), "project": {"id": c.project_id, "name": names.get(c.project_id, "")} if c.project_id else None,
             "team": c.project_id is None and c.about != "me", "quick": c.about == "me"} for c in rows]


@router.get("/chats")
def recent_chats(starred: bool = False, limit: int = 30, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """Your chats across every project (and Team KB), newest first: the side menu's Recents and Starred."""
    q = select(PkChat).where(PkChat.user_id == user.id, or_(PkChat.project_id.is_(None), PkChat.project_id.in_(my_project_ids(db, user)),
                                                             PkChat.visitor.is_(True)))
    if starred:
        q = q.where(PkChat.starred.is_(True))
    return _with_place(db, db.scalars(q.order_by(PkChat.updated_at.desc()).limit(min(max(limit, 1), 100))), user)


@router.get("/search")
def search_everything(q: str = "", user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """⌘K: your projects, your chats (by title or anything said in them) and the sources in your projects."""
    words = [w for w in q.strip().split() if w][:6]
    if not words:
        return {"projects": [], "chats": [], "sources": []}
    like = lambda col: [col.ilike(f"%{w}%") for w in words]
    mine = my_project_ids(db, user)
    projects = db.scalars(select(PkProject).where(PkProject.id.in_(mine), *[or_(a, b) for a, b in zip(like(PkProject.name), like(PkProject.description))])
                          .order_by(PkProject.updated_at.desc()).limit(6)).all()
    by_title = select(PkChat.id).where(PkChat.user_id == user.id, *like(PkChat.title))
    by_text = select(PkMessage.chat_id).where(PkMessage.user_id == user.id, *like(PkMessage.content))
    chats = db.scalars(select(PkChat).where(PkChat.user_id == user.id, or_(PkChat.id.in_(by_title), PkChat.id.in_(by_text)))
                       .order_by(PkChat.updated_at.desc()).limit(8)).all()
    hits = {}
    for c in chats:                                            # the line that matched, for the result's second line
        m = db.scalar(select(PkMessage.content).where(PkMessage.chat_id == c.id, *like(PkMessage.content)).order_by(PkMessage.id.desc()).limit(1))
        if m:
            hits[c.id] = _snippet(m, words[0])
    by_name = and_(*[or_(a, b) for a, b in zip(like(PkSource.title), like(func.coalesce(PkSource.filename, "")))])
    by_body = PkSource.id.in_(select(PkChunk.source_id).where(PkChunk.project_id.in_(mine), *like(PkChunk.text)))
    sources = db.execute(select(PkSource, PkProject.name).join(PkProject, PkProject.id == PkSource.project_id)
                         .where(PkSource.project_id.in_(mine), or_(by_name, by_body))
                         .order_by(by_name.desc(), PkSource.updated_at.desc()).limit(8)).all()
    passage = {}
    for src, _ in sources:                                    # the passage that matched, when it was the text and not the name
        t = db.scalar(select(PkChunk.text).where(PkChunk.source_id == src.id, *like(PkChunk.text)).order_by(PkChunk.position).limit(1))
        if t:
            passage[src.id] = _snippet(t, words[0])
    return {"projects": [{"id": p.id, "name": p.name, "description": p.description} for p in projects],
            "chats": [{**d, "snippet": hits.get(d["id"], "")} for d in _with_place(db, chats, user)],
            "sources": [{"id": s.id, "title": s.title, "kind": s.kind, "project": {"id": s.project_id, "name": n}, "snippet": passage.get(s.id, "")}
                        for s, n in sources]}


def _snippet(text: str, word: str) -> str:
    """A line of plain text around the first match: Markdown marks, table bars and citation numbers taken out."""
    plain = re.sub(r"\s+", " ", re.sub(r"\[\d{1,3}\]|[|*#`>_]+|:?-{3,}:?", " ", text)).strip()
    i = max(plain.lower().find(word.lower()), 0)
    start = max(i - 60, 0)
    if start:                                                  # begin on a whole word
        start = plain.find(" ", start) + 1 or start
    return ("…" if start else "") + plain[start:i + 120].strip()


@router.delete("/projects/{pid}/chats/{cid}")
def remove_chat(pid: int, cid: int, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    c = chat_in(db, access(db, user, pid), user, cid)
    if c.user_id != user.id:
        raise HTTPException(403, "Only the person who asked can delete a chat.")
    db.delete(c)
    db.commit()
    return {"ok": True}


class FeedbackIn(BaseModel):
    rating: Literal["up", "down"] | None     # None takes it back
    note: str = ""                           # what was wrong, for a thumbs down


@router.put("/messages/{mid}/feedback")
def message_feedback(mid: int, b: FeedbackIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    """Thumbs up or down on an answer in one of your own chats (project or Team KB). Kept in the message's meta."""
    m = db.get(PkMessage, mid)
    c = db.get(PkChat, m.chat_id) if m else None
    if not m or not c or c.user_id != user.id or m.role != "assistant":
        raise HTTPException(404, "Message not found")
    meta = dict(m.meta or {})
    if b.rating is None:
        meta.pop("feedback", None)
    else:
        meta["feedback"] = {"rating": b.rating, "note": b.note.strip()[:2000], "at": now().isoformat()}
    m.meta = meta
    db.commit()
    return {"feedback": meta.get("feedback")}


class AskIn(BaseModel):
    question: str
    source_ids: list[int] = []        # empty: every source
    chat_id: int | None = None


def run_ask(db: Session, past: list[dict], question: str, project_ids: list[int], source_ids: list[int] | None) -> tuple[str, list[dict]]:
    """Search these projects and answer, given the chat so far. Returns the answer and the passages it cited.
    Shared by project chats and Team KB. 502 when the AI fails."""
    last = next((m["content"] for m in reversed(past) if m["role"] == "user"), "")
    passages = search(db, project_ids, f"{last} {question}" if last and len(words(question)) < 4 else question, source_ids)   # a short follow-up leans on the question before it
    try:
        text = answer(question, passages, [{"role": m["role"], "content": m["content"]} for m in past])
    except PkError as e:
        raise HTTPException(502, str(e)) from e
    used = sorted({int(n) for n in re.findall(r"\[(\d+)\]", text) if 0 < int(n) <= len(passages)})
    return text, [{"n": n, "source_id": passages[n - 1]["source_id"], "title": passages[n - 1]["title"], "snippet": passages[n - 1]["text"][:700],
                   "by": passages[n - 1]["by"], "project": passages[n - 1]["project"]} for n in used]


@router.post("/projects/{pid}/ask")
def ask(pid: int, b: AskIn, user: User = Depends(pk_user), db: Session = Depends(get_db)):
    a = access(db, user, pid)
    question = b.question.strip()[:4000]
    if not question:
        raise HTTPException(400, "Type a question.")
    ids = list(db.scalars(select(PkSource.id).where(PkSource.project_id == pid, PkSource.id.in_(b.source_ids)))) if b.source_ids else []
    if b.source_ids and not ids:
        raise HTTPException(400, "Pick at least one source to answer from.")
    c = None
    if b.chat_id:
        c = db.get(PkChat, b.chat_id)
        if c is None or c.project_id != pid or c.user_id != user.id:     # a teammate's chat is read-only: you can't ask in it
            raise HTTPException(404, "That chat does not exist.")
    past = messages(db, c) if c else []
    text, cites = run_ask(db, past, question, [pid], ids or None)
    if c is None:
        c = PkChat(project_id=pid, user_id=user.id, title=question[:80], visitor=a.role == "visitor")
        db.add(c)
        db.flush()
    db.add(PkMessage(chat_id=c.id, user_id=user.id, role="user", content=question, source_ids=ids))
    reply = PkMessage(chat_id=c.id, user_id=user.id, role="assistant", content=text, citations=cites, source_ids=ids)
    db.add(reply)
    c.updated_at = now()
    db.commit()
    return {"chat": chat_dict(c, user, user.name), "message": message_dict(reply)}
