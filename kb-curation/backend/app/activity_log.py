"""Activity logs: everything signed-in people do in KB Curation, for the account(s) named in KB_LOGS_VIEWERS.

Four kinds of rows in `activity_logs`:
  chat   every Personal KB and Team KB chat turn: the question, the full answer, its steps, sources, citations, model,
         timing, or the error (assistant.stream calls record_chat)
  api    every API call a signed-in person makes: method, path, query, status, time, and the JSON body of a change with
         passwords, tokens and keys blanked (LogRequests, an ASGI middleware)
  connector  every tool Claude calls through the Claude connector (orbit_connect): the tool, its arguments, its whole answer
  page   every page they open, and
  click  every button, link, tab, menu item or option they click: its label, the element, the link, the page.
         Both come from the browser in batches (POST /api/logs/events, components/activity.tsx); typed text is never sent.

Only accounts listed in KB_LOGS_VIEWERS (names or emails, comma separated) and admin can read them: GET /api/logs (filters,
facets, pages), /api/logs/{id} (everything about one row) and /api/logs/export (CSV). Rows older than KB_LOGS_DAYS
are deleted once a day. Logging never breaks or slows the request it describes: failures are dropped.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
import threading
import time

import anyio
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import BigInteger, Index, Integer, String, Text, delete, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from .config import LOGS_DAYS, LOGS_VIEWERS
from .db import Base, SessionLocal, get_db
from .models import TS, LoginSession, PkProject, User, now
from .users import current_user, token_hash

log = logging.getLogger(__name__)
KINDS = ("chat", "api", "page", "click", "connector")   # connector: a tool Claude called through the Claude connector


class ActivityLog(Base):
    __tablename__ = "activity_logs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(TS, default=now, index=True)
    user_id: Mapped[int | None] = mapped_column(Integer, index=True)
    user_name: Mapped[str] = mapped_column(String(200), default="")
    kind: Mapped[str] = mapped_column(String(10), index=True)          # chat | api | page | click
    session: Mapped[str] = mapped_column(String(40), default="", index=True)   # one browser tab (from the browser)
    path: Mapped[str] = mapped_column(Text, default="")               # the page, or the API path with its query
    method: Mapped[str] = mapped_column(String(8), default="")
    status: Mapped[int | None] = mapped_column(Integer)                # HTTP status; chats: 200 or 500
    ms: Mapped[int | None] = mapped_column(Integer)                    # how long it took
    project_id: Mapped[int | None] = mapped_column(Integer, index=True)
    chat_id: Mapped[int | None] = mapped_column(Integer, index=True)
    summary: Mapped[str] = mapped_column(Text, default="")             # one line for the list, and what the text filter reads
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)          # everything else
    ip: Mapped[str] = mapped_column(String(64), default="")
    agent: Mapped[str] = mapped_column(Text, default="")

    __table_args__ = (Index("ix_activity_logs_user_at", "user_id", "at"),)


# ── recording ─────────────────────────────────────────────────────────────────

SECRET = re.compile(r"pass(word)?|token|secret|api[_-]?key|^key$|authorization|cookie", re.I)


def redact(v, depth: int = 0):
    """The value with anything that looks like a password, token or key blanked, at any depth."""
    if depth > 8:
        return "…"
    if isinstance(v, dict):
        return {k: ("[hidden]" if SECRET.search(str(k)) else redact(x, depth + 1)) for k, x in v.items()}
    if isinstance(v, list):
        return [redact(x, depth + 1) for x in v[:200]]
    if isinstance(v, str) and len(v) > 20000:
        return v[:20000] + "…"
    return v


def record(kind: str, *, user_id: int | None, user_name: str = "", summary: str = "", **fields) -> None:
    """Write one row in its own session. Never raises: a log that can't be written is dropped."""
    try:
        with SessionLocal() as db:
            db.add(ActivityLog(kind=kind, user_id=user_id, user_name=(user_name or "")[:200], summary=(summary or "")[:2000], **fields))
            db.commit()
    except Exception:  # noqa: BLE001
        log.warning("activity log not written (%s)", kind, exc_info=True)


def record_chat(*, user_id: int, user_name: str, project_id: int | None, chat_id: int | None, where: str, question: str,
                answer: str = "", ms: int, ok: bool = True, **detail) -> None:
    """One chat turn, in full."""
    record("chat", user_id=user_id, user_name=user_name, project_id=project_id, chat_id=chat_id, status=200 if ok else 500, ms=ms,
           method="POST", path=where, summary=question[:300], detail=redact({"question": question, "answer": answer, **detail}))


def ip_of(scope_or_request) -> str:
    headers = dict(scope_or_request.get("headers") or []) if isinstance(scope_or_request, dict) else None
    if headers is not None:
        fwd = headers.get(b"x-forwarded-for", b"").decode()
        client = scope_or_request.get("client")
        return (fwd or (client[0] if client else "")).split(",")[-1].strip()[:64]
    r = scope_or_request
    return (r.headers.get("x-forwarded-for") or (r.client.host if r.client else "")).split(",")[-1].strip()[:64]


SKIP = re.compile(r"^/api/logs(/|$)|/chat$")   # the logs themselves; chats are recorded whole by record_chat
CAP = 16000                                    # most bytes of a request body kept


SECTIONS = {"home": "Home", "servicenow": "To do", "servicenow/kb": "Knowledge base", "map": "Knowledge Map", "servicenow/web-pages": "Web pages",
            "servicenow/changes": "Page changes", "servicenow/publish": "Release", "history": "History", "feedback": "Feedback",
            "support-site": "Support site", "servicenow/insights": "Insights", "signal": "Signal", "chatbot": "Chatbot KB", "chatbot/review": "Chatbot review",
            "chatbot/links": "Categories and links", "chatbot/checks": "Release check", "chatbot/publish": "Publish", "chatbot/web": "Web chatbot",
            "chatbot/voice": "Voice agent", "users": "Users", "settings": "Settings", "servicenow/how-it-works": "How it works"}
TOP = {"": "All knowledge bases", "personal": "Personal KB projects", "personal/team": "Team KB", "work": "Orbit & Worklog", "logs": "Logs",
       "settings": "Settings", "products": "Products", "login": "Sign in", "search": "Search", "map": "Knowledge Map"}


def page_label(db: Session, path: str) -> str:
    """What a page is, in words: "Personal KB · Handbook · chat 12", "TTU K-12 · Release", "Logs"."""
    bare, _, query = path.partition("?")
    parts = [x for x in bare.strip("/").split("/") if x]
    key = "/".join(parts)
    chat = re.search(r"(?:^|&)chat=(\d+)", query)
    if parts[:1] == ["personal"] and len(parts) == 2 and parts[1].isdigit():
        name = db.scalar(select(PkProject.name).where(PkProject.id == int(parts[1]))) or f"project {parts[1]}"
        return f"Personal KB · {name}" + (f" · chat {chat[1]}" if chat else "")
    if key in TOP:
        return TOP[key] + (f" · chat {chat[1]}" if chat and key == "personal/team" else "")
    if parts[:1] == ["work"]:
        return "Orbit & Worklog · " + " ".join(parts[1:])
    if parts[:1] == ["support"] and len(parts) > 1:
        return f"Support site · {parts[1]}"
    if parts:                                                  # /<kb>/<section>
        from .models import Chatbot
        bot = db.scalar(select(Chatbot.name).where(Chatbot.key == parts[0]))
        if bot:
            rest = "/".join(parts[1:])
            sec = SECTIONS.get(rest) or ("Article" if "/article/" in f"/{rest}/" else rest.replace("/", " · ") or "Overview")
            return f"{bot} · {sec}"
    return bare or "/"


def _who(token: str | None) -> tuple[int | None, str]:
    if not token:
        return None, ""
    try:
        with SessionLocal() as db:
            s = db.get(LoginSession, token_hash(token))
            u = db.get(User, s.user_id) if s and s.expires_at > now() else None
            return (u.id, u.name) if u else (None, "")
    except Exception:  # noqa: BLE001
        return None, ""


class LogRequests:
    """ASGI middleware: one `api` row for each API call by a signed-in person, written after the response has gone.
    It copies the request body as the app reads it (never reads it ahead), so uploads and streams are untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if not path.startswith("/api/") or SKIP.search(path) or scope.get("method") == "OPTIONS":
            return await self.app(scope, receive, send)
        started, body, status = time.monotonic(), bytearray(), {"code": None}

        async def recv():
            msg = await receive()
            if msg.get("type") == "http.request" and len(body) < CAP:
                body.extend(msg.get("body", b"")[: CAP - len(body)])
            return msg

        async def snd(msg):
            if msg.get("type") == "http.response.start":
                status["code"] = msg.get("status")
            await send(msg)

        try:
            await self.app(scope, recv, snd)
        finally:
            try:
                cookies = dict(p.split("=", 1) for p in dict(scope.get("headers") or []).get(b"cookie", b"").decode().split("; ") if "=" in p)
                uid, name = _who(cookies.get("kb_session"))
                if uid:
                    headers = dict(scope.get("headers") or [])
                    ctype = headers.get(b"content-type", b"").decode()
                    payload = None
                    if body and "json" in ctype:
                        try:
                            payload = redact(json.loads(body.decode("utf-8", "replace")))
                        except ValueError:
                            payload = body[:2000].decode("utf-8", "replace")
                    elif body:
                        payload = f"[{len(body)} bytes of {ctype or 'data'}]"
                    if "/login" in path or "password" in path:   # sign-in and password routes: nothing but the name is kept
                        payload = {k: (v if k == "name" else "[hidden]") for k, v in payload.items()} if isinstance(payload, dict) else None
                    qs = scope.get("query_string", b"").decode()
                    pid = re.search(r"/projects/(\d+)", path)
                    await anyio.to_thread.run_sync(lambda kw=dict(
                        user_id=uid, user_name=name, method=scope.get("method", ""), path=path + (f"?{qs}" if qs else ""),
                        status=status["code"], ms=int((time.monotonic() - started) * 1000), project_id=int(pid[1]) if pid else None,
                        summary=f"{scope.get('method', '')} {path}", ip=ip_of(scope), agent=headers.get(b"user-agent", b"").decode()[:400],
                        detail={"query": qs, "body": payload, "content_type": ctype}): record("api", **kw))
            except Exception:  # noqa: BLE001
                log.debug("api log not written", exc_info=True)


def purge() -> int:
    """Delete rows older than KB_LOGS_DAYS. Returns how many."""
    with SessionLocal() as db:
        n = db.execute(delete(ActivityLog).where(ActivityLog.at < now() - timedelta(days=LOGS_DAYS))).rowcount
        db.commit()
        return n


def _daily() -> None:
    while True:
        try:
            purge()
        except Exception:  # noqa: BLE001
            log.warning("activity log purge failed", exc_info=True)
        time.sleep(24 * 3600)


def start_background() -> None:
    threading.Thread(target=_daily, name="activity-log-purge", daemon=True).start()


# ── who may read them ─────────────────────────────────────────────────────────

def can_view(user: User) -> bool:
    """Admins named in KB_LOGS_VIEWERS (by name or email, any case)."""
    names = {x.strip().lower() for x in LOGS_VIEWERS.split(",") if x.strip()}
    return bool(user.is_admin and names & {user.name.lower(), (user.email or "").lower()})


def viewer(user: User = Depends(current_user)) -> User:
    if not can_view(user):
        raise HTTPException(404, "Not found")              # as if there were no logs at all
    return user


# ── routes ────────────────────────────────────────────────────────────────────

router = APIRouter(prefix="/api/logs")


@router.post("/events")
async def events(request: Request, user: User = Depends(current_user)):
    """Page views and clicks from the browser, in batches. Sent as text (a beacon), read as JSON."""
    try:
        data = json.loads((await request.body())[:200_000] or b"{}")
    except ValueError:
        raise HTTPException(400, "Not JSON")
    session = str(data.get("session") or "")[:40]
    agent, ip = request.headers.get("user-agent", "")[:400], ip_of(request)
    rows = []
    db = SessionLocal()
    for e in (data.get("events") or [])[:200]:
        if not isinstance(e, dict) or e.get("kind") not in ("page", "click"):
            continue
        path = str(e.get("path") or "")[:1000]
        text = re.sub(r"\s+", " ", str(e.get("text") or "")).strip()[:300]
        pid = re.search(r"^/personal/(\d+)", path)
        chat = re.search(r"[?&]chat=(\d+)", path)
        try:
            at = datetime.fromisoformat(str(e.get("at")).replace("Z", "+00:00")) if e.get("at") else now()
        except ValueError:
            at = now()
        detail = {k: str(e[k])[:1000] for k in ("title", "el", "href", "area", "referrer", "size") if e.get(k)}
        where = page_label(db, path)
        detail["page"] = where
        rows.append(ActivityLog(kind=e["kind"], at=at, user_id=user.id, user_name=user.name, session=session, path=path,
                                project_id=int(pid[1]) if pid else None, chat_id=int(chat[1]) if chat else None,
                                summary=(f"Opened {where}" if e["kind"] == "page" else f"Clicked “{text or detail.get('el', '?')}”"),
                                detail={**detail, "text": text} if text else detail, ip=ip, agent=agent))
    try:
        if rows:
            db.add_all(rows)
            db.commit()
    except Exception:  # noqa: BLE001
        log.warning("page views and clicks not written", exc_info=True)
    finally:
        db.close()
    return {"ok": True, "saved": len(rows)}


RANGES = {"1h": timedelta(hours=1), "7d": timedelta(days=7), "30d": timedelta(days=30)}


def _since(range_: str, tz: int, since: str) -> str:
    """The start of a named range ("1h", "today", "7d", "30d"), worked out here so every screen agrees. `tz`: the
    browser's offset from UTC in minutes (as JavaScript's getTimezoneOffset gives it), for where "today" starts."""
    if range_ in RANGES:
        return (now() - RANGES[range_]).isoformat()
    if range_ == "today":
        local = now() - timedelta(minutes=tz)
        return (local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=tz)).isoformat()
    return since


def _filtered(db: Session, kind: str, user: str, project: str, q: str, path: str, status: str, session: str, chat: str,
              since: str, until: str, method: str = ""):
    s = select(ActivityLog)
    if method == "changes":                                   # API calls that change something (and every non-API row)
        s = s.where(or_(ActivityLog.kind != "api", ActivityLog.method != "GET"))
    if kind:
        s = s.where(ActivityLog.kind.in_([k for k in kind.split(",") if k in KINDS]))
    if user:
        s = s.where(ActivityLog.user_id.in_([int(x) for x in user.split(",") if x.isdigit()]))
    if project:
        s = s.where(ActivityLog.project_id.in_([int(x) for x in project.split(",") if x.isdigit()]))
    if chat.isdigit():
        s = s.where(ActivityLog.chat_id == int(chat))
    if session:
        s = s.where(ActivityLog.session == session)
    if path:
        s = s.where(ActivityLog.path.ilike(f"%{path}%"))
    if status == "error":
        s = s.where(ActivityLog.status >= 400)
    elif status == "ok":
        s = s.where(or_(ActivityLog.status.is_(None), ActivityLog.status < 400))
    for w in q.split()[:8]:                                    # every word, in the summary, the page or anywhere in the detail
        s = s.where(or_(ActivityLog.summary.ilike(f"%{w}%"), ActivityLog.path.ilike(f"%{w}%"), func.cast(ActivityLog.detail, Text).ilike(f"%{w}%")))
    for v, op in ((since, ">="), (until, "<")):
        if v:
            try:
                t = datetime.fromisoformat(v.replace("Z", "+00:00"))
            except ValueError:
                raise HTTPException(400, f"Can't read the date {v}")
            s = s.where(ActivityLog.at >= t if op == ">=" else ActivityLog.at < t)
    return s


def _row(r: ActivityLog, names: dict[int, str], full: bool = False) -> dict:
    d = r.detail or {}
    out = {"id": r.id, "at": r.at, "kind": r.kind, "user_id": r.user_id, "user": r.user_name, "session": r.session, "path": r.path,
           "method": r.method, "status": r.status, "ms": r.ms, "project_id": r.project_id, "project": names.get(r.project_id or 0, ""),
           "chat_id": r.chat_id, "summary": r.summary}
    if full:
        return {**out, "detail": d, "ip": r.ip, "agent": r.agent}
    # the list: a short preview of what matters for each kind
    preview = (d.get("answer") or "")[:240] if r.kind == "chat" else d.get("page", "") if r.kind == "click" else ""
    if r.kind == "api" and d.get("body") not in (None, "", {}):
        preview = json.dumps(d["body"], default=str)[:240]
    return {**out, "preview": preview, "error": d.get("error", "")}



@router.get("")
def list_logs(kind: str = "", user: str = "", project: str = "", q: str = "", path: str = "", status: str = "", session: str = "",
              chat: str = "", since: str = "", until: str = "", range: str = "", tz: int = 0, method: str = "", page: int = 1, size: int = 50,
              _: User = Depends(viewer), db: Session = Depends(get_db)):
    since = _since(range, tz, since)
    s = _filtered(db, kind, user, project, q, path, status, session, chat, since, until, method)
    total = db.scalar(select(func.count()).select_from(s.subquery())) or 0
    size = min(max(size, 10), 200)
    rows = db.scalars(s.order_by(ActivityLog.at.desc(), ActivityLog.id.desc()).offset((max(page, 1) - 1) * size).limit(size)).all()
    names = dict(db.execute(select(PkProject.id, PkProject.name)).all())
    # what the filters can offer, counted within the time range only (so picking one doesn't hide the others)
    base = _filtered(db, "", "", "", "", "", "", "", "", since, until).subquery()
    kinds = dict(db.execute(select(base.c.kind, func.count()).group_by(base.c.kind)).all())
    people = db.execute(select(base.c.user_id, func.max(base.c.user_name), func.count()).where(base.c.user_id.is_not(None))
                        .group_by(base.c.user_id).order_by(func.count().desc())).all()
    projects = db.execute(select(base.c.project_id, func.count()).where(base.c.project_id.is_not(None)).group_by(base.c.project_id)
                          .order_by(func.count().desc()).limit(50)).all()
    return {"items": [_row(r, names) for r in rows], "total": total, "page": max(page, 1), "size": size,
            "facets": {"kinds": {k: kinds.get(k, 0) for k in KINDS},
                       "people": [{"id": i, "name": n, "count": c} for i, n, c in people],
                       "projects": [{"id": i, "name": names.get(i, f"Project {i}"), "count": c} for i, c in projects]}}


@router.get("/export")
def export(kind: str = "", user: str = "", project: str = "", q: str = "", path: str = "", status: str = "", session: str = "",
           chat: str = "", since: str = "", until: str = "", range: str = "", tz: int = 0, method: str = "",
           _: User = Depends(viewer), db: Session = Depends(get_db)):
    """The filtered rows as CSV (newest first, at most 20,000), with the full detail as JSON in the last column."""
    rows = db.scalars(_filtered(db, kind, user, project, q, path, status, session, chat, _since(range, tz, since), until, method)
                      .order_by(ActivityLog.at.desc()).limit(20000)).all()
    names = dict(db.execute(select(PkProject.id, PkProject.name)).all())
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["time", "person", "kind", "summary", "project", "chat", "method", "path", "status", "ms", "session", "ip", "detail"])
    for r in rows:
        w.writerow([r.at.isoformat(), r.user_name, r.kind, r.summary, names.get(r.project_id or 0, ""), r.chat_id or "", r.method, r.path,
                    r.status or "", r.ms or "", r.session, r.ip, json.dumps(r.detail or {}, default=str)])
    stamp = now().strftime("%Y%m%d-%H%M")
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="kb-curation-logs-{stamp}.csv"'})


@router.get("/{lid}")
def one(lid: int, _: User = Depends(viewer), db: Session = Depends(get_db)):
    r = db.get(ActivityLog, lid)
    if not r:
        raise HTTPException(404, "Not found")
    names = dict(db.execute(select(PkProject.id, PkProject.name)).all())
    return _row(r, names, full=True)
