"""How Claude reaches Orbit.

- The connector: a remote MCP server at /mcp (Streamable HTTP, stateless, JSON responses). claude.ai and Claude Desktop
  sign in with OAuth 2.1 (dynamic client registration + PKCE; the person approves on Orbit's own page). Claude Code
  sends a personal access token. Both are Bearer tokens on every request.
- Claude Code sync: a hook script (served at /api/orbit/hook/script) posts a trimmed transcript when a session ends or is
  compacted, only for folders the person turned on, and asks for "where you left off" when a session starts.

Behind nginx the API lives under a path (/kb-curation-api), so every URL Orbit hands out is built from
KB_PUBLIC_API_BASE / KB_PUBLIC_WEB_BASE.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import time

from . import activity_log, ai, atlas_tools, orbit_ai, pk_tools, work_core as core, work_tools as tools
from .config import PUBLIC_API_BASE, PUBLIC_WEB_BASE, WEB_ORIGIN
from .db import get_db
from .models import User, now
from .work_models import OrbitFolder, OrbitOAuthClient, OrbitOAuthCode, OrbitSession, OrbitToken
from .users import can_connect, can_work, connect_user, work_user

router = APIRouter()               # /mcp, /.well-known/*, /oauth/*  (outside /api, as OAuth clients expect)
api = APIRouter(prefix="/api/orbit")
ACCESS_LIFE, REFRESH_LIFE = timedelta(days=1), timedelta(days=90)
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


def api_base() -> str:
    return (PUBLIC_API_BASE or "http://localhost:8010").rstrip("/")


def web_base() -> str:
    return (PUBLIC_WEB_BASE or WEB_ORIGIN).rstrip("/")


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def issue(db: Session, user: User, kind: str, name: str = "", client_id: str | None = None) -> tuple[str, OrbitToken]:
    raw = {"personal": "orb_", "access": "orba_", "refresh": "orbr_"}[kind] + secrets.token_urlsafe(32)
    life = {"access": ACCESS_LIFE, "refresh": REFRESH_LIFE}.get(kind)
    t = OrbitToken(user_id=user.id, kind=kind, name=name[:80], token_hash=_hash(raw), prefix=raw[:10], client_id=client_id,
                   expires_at=now() + life if life else None)
    db.add(t)
    db.flush()
    return raw, t


def _bearer(request: Request) -> str | None:
    h = request.headers.get("authorization") or ""
    return h[7:].strip() if h.lower().startswith("bearer ") else None


def _challenge() -> dict:
    return {"WWW-Authenticate": f'Bearer realm="orbit", resource_metadata="{api_base()}/.well-known/oauth-protected-resource/mcp"'}


def token_user(request: Request, db: Session = Depends(get_db)) -> User:
    """The person behind the Bearer token (personal or OAuth access). 401 with the OAuth hint otherwise."""
    raw = _bearer(request)
    t = db.scalar(select(OrbitToken).where(OrbitToken.token_hash == _hash(raw))) if raw else None
    if not t or t.revoked or t.kind == "refresh" or (t.expires_at and t.expires_at < now()):
        raise HTTPException(401, "Sign in to Orbit, or send an Orbit token.", headers=_challenge())
    user = db.get(User, t.user_id)
    if not user or not can_connect(user):
        raise HTTPException(403, "Neither Orbit nor Personal KB is turned on for this account.")
    if not t.last_used_at or (now() - t.last_used_at).total_seconds() > 300:
        t.last_used_at = now()
        db.commit()
    request.state.orbit_token = t
    return user


# ── MCP ───────────────────────────────────────────────────────────────────────

ORBIT_HELP = ("Orbit is this person's work tracker (Worklog) and work map: projects with keys (KBC), issues (KBC-12), sprints, "
              "comments, time logged, and where each project was left off. For 'what am I working on' use orbit_my_work; to create or "
              "change issues (also for teammates) use orbit_create_issue / orbit_update_issue. At the start of a task, call "
              "orbit_where_left_off. When the person says what they did, or a piece of work ends, call orbit_log_work.")
PK_HELP = ("Personal KB is this person's own knowledge bases of files and notes, with chats that answer from them. To continue a "
           "Personal KB chat here (\"continue my Personal KB chat …\", a chat id), call pk_open_chat first, follow the project's "
           "instructions, answer from its sources with pk_search and pk_read_source, and cite them by title. When they're done or "
           "ask, save the new turns back with pk_save_to_chat so the chat in Personal KB is complete.")
INSTRUCTIONS = ORBIT_HELP + " " + PK_HELP                  # kept for anything that imports it


def _tools_for(user: User) -> list:
    """The tools this person may use: Orbit's with Orbit access, Personal KB's with Personal KB."""
    return [*(tools.TOOLS if can_work(user) else []), *((pk_tools.TOOLS + atlas_tools.TOOLS) if pk_tools.can_use(user) else [])]


def _help_for(user: User) -> str:
    return " ".join(h for h, on in ((ORBIT_HELP, can_work(user)), (PK_HELP, pk_tools.can_use(user)), (atlas_tools.HELP, pk_tools.can_use(user))) if on)


def _rpc_error(id_, code: int, msg: str) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": msg}}


def _handle(db: Session, user: User, via: str, msg: dict) -> dict | None:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _rpc_error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid request")
    method, id_, params = msg["method"], msg.get("id"), msg.get("params") or {}
    if id_ is None:                                            # a notification: nothing to answer
        return None
    if method == "initialize":
        want = params.get("protocolVersion")
        return {"jsonrpc": "2.0", "id": id_, "result": {
            "protocolVersion": want if want in PROTOCOLS else PROTOCOLS[1],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "orbit", "title": "KB Curation: Orbit and Personal KB", "version": "1.1.0"},
            "instructions": _help_for(user)}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": id_, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": id_, "result": {"tools": [
            t.schema() | {"title": t.name.replace("orbit_", "").replace("pk_", "Personal KB: ").replace("atlas_", "Atlas: ").replace("_", " ").capitalize(),
                          "annotations": {"readOnlyHint": not t.writes, "destructiveHint": False, "openWorldHint": False}} for t in _tools_for(user)]}}
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        allowed = {t.name: t for t in _tools_for(user)}
        if name not in allowed:
            return _rpc_error(id_, -32602, f"Unknown tool: {name}")
        ctx = core.Ctx(user, origin="connector", via=via)
        started = time.monotonic()
        try:
            text, err = tools.call(db, ctx, name, args if isinstance(args, dict) else {}, table=allowed)
        except ai.AIError as e:
            text, err = f"Orbit's AI is unavailable: {e}", True
        activity_log.record("connector", user_id=user.id, user_name=user.name, method="TOOL", path=name, status=500 if err else 200,
                            ms=int((time.monotonic() - started) * 1000), summary=f"{via}: {name}",
                            chat_id=int(args["chat"]) if name.startswith("pk_") and str(args.get("chat", "")).isdigit() else None,
                            detail=activity_log.redact({"tool": name, "arguments": args, "result": text, "via": via}))
        return {"jsonrpc": "2.0", "id": id_, "result": {"content": [{"type": "text", "text": text}], "isError": err}}
    if method in ("resources/list", "prompts/list"):
        return {"jsonrpc": "2.0", "id": id_, "result": {"resources" if method.startswith("resources") else "prompts": []}}
    return _rpc_error(id_, -32601, f"Method not found: {method}")


@router.post("/mcp")
async def mcp(request: Request, user: User = Depends(token_user), db: Session = Depends(get_db)):
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JSONResponse(_rpc_error(None, -32700, "Parse error"), status_code=400)
    t = getattr(request.state, "orbit_token", None)
    via = "Claude Code" if t and t.kind == "personal" else "Claude"
    ua = (request.headers.get("user-agent") or "").lower()
    if "claude-code" in ua or "claude code" in ua:
        via = "Claude Code"
    batch = body if isinstance(body, list) else [body]
    out = [r for r in (_handle(db, user, via, m) for m in batch) if r is not None]
    headers = {"MCP-Protocol-Version": request.headers.get("mcp-protocol-version") or PROTOCOLS[1]}
    if not out:
        return Response(status_code=202, headers=headers)
    return JSONResponse(out if isinstance(body, list) else out[0], headers=headers)


@router.get("/mcp")
def mcp_get():
    return Response(status_code=405, headers={"Allow": "POST"})


@router.delete("/mcp")
def mcp_delete():
    return Response(status_code=405, headers={"Allow": "POST"})


# ── OAuth 2.1 for claude.ai / Claude Desktop ──────────────────────────────────

def _resource_meta():
    return {"resource": f"{api_base()}/mcp", "authorization_servers": [api_base()], "bearer_methods_supported": ["header"],
            "scopes_supported": ["orbit"], "resource_name": "Orbit"}


def _server_meta():
    b = api_base()
    return {"issuer": b, "authorization_endpoint": f"{b}/oauth/authorize", "token_endpoint": f"{b}/oauth/token",
            "registration_endpoint": f"{b}/oauth/register", "revocation_endpoint": f"{b}/oauth/revoke",
            "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"], "scopes_supported": ["orbit"],
            "subject_types_supported": ["public"], "id_token_signing_alg_values_supported": ["none"]}


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
def protected_resource():
    return _resource_meta()


@router.get("/.well-known/oauth-authorization-server")
@router.get("/.well-known/openid-configuration")
def authorization_server():
    return _server_meta()


def _redirect_ok(uri: str) -> bool:
    try:
        u = urlsplit(uri)
    except ValueError:
        return False
    return (u.scheme == "https" and bool(u.netloc)) or (u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1", "::1"))


@router.post("/oauth/register")
async def register(request: Request, db: Session = Depends(get_db)):
    try:
        b = await request.json()
    except json.JSONDecodeError:
        raise HTTPException(400, "Expected JSON")
    uris = b.get("redirect_uris") if isinstance(b, dict) else None
    if not isinstance(uris, list) or not uris or not all(isinstance(u, str) and _redirect_ok(u) for u in uris):
        return JSONResponse({"error": "invalid_redirect_uri", "error_description": "redirect_uris must be https (or http on localhost)"}, 400)
    if (db.scalar(select(func.count()).select_from(OrbitOAuthClient)) or 0) > 5000:
        return JSONResponse({"error": "invalid_client_metadata", "error_description": "Too many clients"}, 400)
    c = OrbitOAuthClient(client_id="orbc_" + secrets.token_urlsafe(16), name=str(b.get("client_name") or "")[:200], redirect_uris=uris[:10])
    db.add(c)
    db.commit()
    return JSONResponse({"client_id": c.client_id, "client_id_issued_at": int(c.created_at.timestamp()), "client_name": c.name,
                         "redirect_uris": c.redirect_uris, "token_endpoint_auth_method": "none",
                         "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]}, 201)


def _client(db: Session, client_id: str, redirect_uri: str) -> OrbitOAuthClient | None:
    c = db.get(OrbitOAuthClient, client_id or "")
    return c if c and redirect_uri in (c.redirect_uris or []) else None


@router.get("/oauth/authorize")
def authorize(request: Request, db: Session = Depends(get_db)):
    """Check the request, then send the browser to Orbit's own page, where the signed-in person approves it."""
    q = dict(request.query_params)
    c = _client(db, q.get("client_id", ""), q.get("redirect_uri", ""))
    if c is None:
        return PlainTextResponse("Unknown client or redirect address.", 400)
    bad = None
    if q.get("response_type") != "code":
        bad = "unsupported_response_type"
    elif not q.get("code_challenge") or q.get("code_challenge_method", "S256") != "S256":
        bad = "invalid_request"
    if bad:
        return RedirectResponse(f"{q['redirect_uri']}?{urlencode({'error': bad, 'state': q.get('state', '')})}", 302)
    keep = {k: q[k] for k in ("client_id", "redirect_uri", "code_challenge", "state", "scope") if k in q}
    return RedirectResponse(f"{web_base()}/orbit/authorize?{urlencode(keep)}", 302)


class ApproveIn(BaseModel):
    client_id: str
    redirect_uri: str
    code_challenge: str
    state: str = ""
    approve: bool = True


@api.get("/oauth/client")
def oauth_client(client_id: str, redirect_uri: str, user: User = Depends(connect_user), db: Session = Depends(get_db)):
    c = _client(db, client_id, redirect_uri)
    if c is None:
        raise HTTPException(400, "This sign-in link isn't valid any more. Start again from Claude.")
    return {"name": c.name or "An app", "host": urlsplit(redirect_uri).hostname, "user": user.name,
            "orbit": can_work(user), "personal_kb": pk_tools.can_use(user)}   # what it will be able to use, for the approval page


@api.post("/oauth/approve")
def approve(b: ApproveIn, user: User = Depends(connect_user), db: Session = Depends(get_db)):
    c = _client(db, b.client_id, b.redirect_uri)
    if c is None:
        raise HTTPException(400, "This sign-in link isn't valid any more. Start again from Claude.")
    if not b.approve:
        return {"redirect": f"{b.redirect_uri}?{urlencode({'error': 'access_denied', 'state': b.state})}"}
    code = secrets.token_urlsafe(32)
    db.add(OrbitOAuthCode(code_hash=_hash(code), client_id=c.client_id, user_id=user.id, redirect_uri=b.redirect_uri,
                          challenge=b.code_challenge, expires_at=now() + timedelta(minutes=10)))
    db.commit()
    return {"redirect": f"{b.redirect_uri}?{urlencode({'code': code, 'state': b.state})}"}


def _token_error(err: str, desc: str = "") -> JSONResponse:
    return JSONResponse({"error": err, "error_description": desc}, 400, headers={"Cache-Control": "no-store"})


def _pair(db: Session, user: User, c: OrbitOAuthClient) -> JSONResponse:
    access, _ = issue(db, user, "access", c.name or "Claude", c.client_id)
    refresh, _ = issue(db, user, "refresh", c.name or "Claude", c.client_id)
    db.commit()
    return JSONResponse({"access_token": access, "token_type": "Bearer", "expires_in": int(ACCESS_LIFE.total_seconds()),
                         "refresh_token": refresh, "scope": "orbit"}, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


@router.post("/oauth/token")
async def token(request: Request, db: Session = Depends(get_db)):
    ct = request.headers.get("content-type") or ""
    f = dict(await request.form()) if "form" in ct else (await request.json() if "json" in ct else {})
    grant = f.get("grant_type")
    c = db.get(OrbitOAuthClient, str(f.get("client_id") or ""))
    if c is None:
        return _token_error("invalid_client", "Unknown client")
    if grant == "authorization_code":
        row = db.get(OrbitOAuthCode, _hash(str(f.get("code") or "")))
        if row is None or row.client_id != c.client_id or row.expires_at < now() or row.redirect_uri != f.get("redirect_uri"):
            return _token_error("invalid_grant", "The code is wrong or expired")
        verifier = str(f.get("code_verifier") or "")
        expect = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        db.delete(row)                                         # a code works once
        db.commit()
        if not verifier or not secrets.compare_digest(expect, row.challenge):
            return _token_error("invalid_grant", "PKCE check failed")
        return _pair(db, db.get(User, row.user_id), c)
    if grant == "refresh_token":
        t = db.scalar(select(OrbitToken).where(OrbitToken.token_hash == _hash(str(f.get("refresh_token") or "")), OrbitToken.kind == "refresh"))
        if t is None or t.revoked or t.client_id != c.client_id or (t.expires_at and t.expires_at < now()):
            return _token_error("invalid_grant", "The refresh token is wrong or expired")
        t.revoked = True                                       # rotate
        for old in db.scalars(select(OrbitToken).where(OrbitToken.user_id == t.user_id, OrbitToken.client_id == c.client_id,
                                                        OrbitToken.kind == "access", OrbitToken.revoked.is_(False))):
            old.revoked = True
        return _pair(db, db.get(User, t.user_id), c)
    return _token_error("unsupported_grant_type")


@router.post("/oauth/revoke")
async def revoke(request: Request, db: Session = Depends(get_db)):
    f = dict(await request.form())
    t = db.scalar(select(OrbitToken).where(OrbitToken.token_hash == _hash(str(f.get("token") or ""))))
    if t:
        t.revoked = True
        db.commit()
    return Response(status_code=200)


# ── Claude Code sync ──────────────────────────────────────────────────────────

class HookIn(BaseModel):
    session_id: str
    cwd: str
    event: str = ""
    transcript: str = ""
    title: str = ""
    started_at: str | None = None
    shape: dict | None = None        # how the session ran: turns, minutes worked, the agents it started (atlas_tools.set_shape)


class StartIn(BaseModel):
    cwd: str


@api.post("/hook/claude-code")
def hook(b: HookIn, user: User = Depends(token_user), db: Session = Depends(get_db)):
    """A Claude Code session ended, was compacted, or went on a while. Kept and read only for folders with sync on."""
    path = b.cwd.strip()[:1000]
    if not path or not b.session_id:
        raise HTTPException(400, "cwd and session_id are needed")
    if b.event == "Backfill":                                  # only how a session Atlas already keeps ran: nothing new is stored
        done = pk_tools.can_use(user) and atlas_tools.set_shape(db, user, b.session_id, b.shape)
        db.commit()
        return {"shape": bool(done)}
    kept = False
    if pk_tools.can_use(user):                                 # Atlas keeps it when the person turned that on (its own switch)
        kept = atlas_tools.capture_code(db, user, b.session_id, path, b.transcript, b.title, _ts(b.started_at), b.event, b.shape)
    f = core.folder_for(db, user, path)
    s = db.scalar(select(OrbitSession).where(OrbitSession.user_id == user.id, OrbitSession.origin == "claude_code",
                                             OrbitSession.external_id == b.session_id[:200]))
    if s is None and b.event in ("SessionEnd", "PreCompact", "Stop"):
        f.sessions += 1
    if not f.sync:
        db.commit()
        return {"synced": False, "atlas": kept, "message": f"{path} isn't synced to Orbit. Turn it on in Orbit → Connect Claude."}
    text = b.transcript[-400_000:]
    if s is None:
        s = OrbitSession(user_id=user.id, origin="claude_code", external_id=b.session_id[:200], folder=path, title=b.title[:300],
                         status="new", project_id=f.project_id, started_at=_ts(b.started_at))
        db.add(s)
    if len(text) > len(s.text or ""):
        s.text, s.updated_at = text, now()
        if s.status in ("applied", "nothing", "error"):
            s.status = "new"
    s.title = s.title or b.title[:300]
    db.commit()
    fresh = len(s.text) - s.read_upto
    if ai.enabled() and (fresh >= 2000 or (b.event in ("SessionEnd", "PreCompact") and fresh >= 200)):
        orbit_ai.queue_session(s.id)
    return {"synced": True, "atlas": kept, "session": s.id}


@api.post("/hook/claude-code/start")
def hook_start(b: StartIn, user: User = Depends(token_user), db: Session = Depends(get_db)):
    """A session is starting in this folder: hand Claude where its project was left off and what is open."""
    remembered = atlas_tools.start_context(db, user, b.cwd.strip()) if pk_tools.can_use(user) else ""
    f = db.scalar(select(OrbitFolder).where(OrbitFolder.user_id == user.id, OrbitFolder.path == b.cwd.strip()))
    if not f or not f.sync or not f.project_id:
        return {"context": remembered}
    try:
        md = core.memory(db, user, f.project_id)
    except HTTPException:
        return {"context": remembered}
    return {"context": "Context from Orbit / Worklog (this folder's project; keep it in mind. If the Orbit connector is available, "
                       "update issues with orbit_update_issue and log progress with orbit_log_work):\n\n" + md
                       + ("\n\n" + remembered if remembered else "")}


def _ts(v):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")) if v else None
    except ValueError:
        return None


@api.get("/hook/script", response_class=PlainTextResponse)
def hook_script():
    return HOOK_SCRIPT


@api.get("/bridge/script", response_class=PlainTextResponse)
def bridge_script():
    """The local connector Claude runs on the person's computer: it passes each message to /mcp with their key."""
    return BRIDGE_SCRIPT


@api.get("/hook/install.sh", response_class=PlainTextResponse)
def install_script():
    return INSTALL.replace("__API__", api_base())


HOOK_SCRIPT = r'''#!/usr/bin/env python3
"""Orbit sync for Claude Code (installed by Orbit → Connect Claude).

Claude Code runs this on SessionStart, Stop, PreCompact and SessionEnd. It sends Orbit the conversation's text (what
you and Claude wrote, plus which tools touched which files; never tool output or file contents), and only Orbit decides
whether to keep it: folders you have not turned on in Orbit are not stored. On SessionStart it asks Orbit where this
folder's work was left off and hands that to Claude. It never blocks Claude: any problem is ignored.
Config: ~/.config/orbit/config.json {"url": ..., "token": ...}
"""
import datetime, json, os, subprocess, sys, time, urllib.error, urllib.request

HOME = os.path.expanduser("~/.config/orbit")
STATE = os.path.join(HOME, "state.json")
THROTTLE = 20 * 60          # on Stop (after each reply), send at most every 20 minutes per session


def post(cfg, path, body, timeout=10):
    url, data = cfg["url"].rstrip("/") + path, json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + cfg["token"],
                                          "User-Agent": "orbit-claude-code-hook/2"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.URLError as e:
        if isinstance(e, urllib.error.HTTPError) or "CERTIFICATE" not in str(e).upper():
            raise
    # This Python does not know the authority that signed the server's certificate (common with python.org builds on
    # a Mac). curl checks it against the system's own list, so the certificate is still verified. The key goes to curl
    # in a file only this user can read, never on the command line.
    conf = os.path.join(HOME, ".curl-%d" % os.getpid())
    with os.fdopen(os.open(conf, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write('url = "%s"\nheader = "Content-Type: application/json"\nheader = "Authorization: Bearer %s"\n'
                'user-agent = "orbit-claude-code-hook/2"\ndata-binary = "@-"\nsilent\nfail\nmax-time = %d\n' % (url, cfg["token"], timeout))
    try:
        out = subprocess.run(["curl", "-K", conf], input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout + 5, check=True).stdout
    finally:
        os.remove(conf)
    return json.loads(out or b"{}")


def condense(path):
    out, title, started = [], "", None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("isSidechain") or e.get("type") not in ("user", "assistant"):
                continue
            started = started or e.get("timestamp")
            msg = e.get("message") or {}
            content = msg.get("content")
            if isinstance(content, str):
                blocks = [{"type": "text", "text": content}]
            else:
                blocks = content if isinstance(content, list) else []
            for b in blocks:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "text" and b.get("text", "").strip():
                    t = b["text"].strip()
                    if e["type"] == "user" and (t.startswith("<command-") or t.startswith("<local-command") or t.startswith("<system-reminder")):
                        continue
                    who = "Person" if e["type"] == "user" else "Claude"
                    out.append(f"{who}: {t[:30000]}")
                    if who == "Person" and not title:
                        title = t.splitlines()[0][:120]
                elif b.get("type") == "tool_use":
                    inp = b.get("input") or {}
                    target = inp.get("file_path") or inp.get("path") or inp.get("notebook_path") or inp.get("pattern") or ""
                    out.append(f"[Claude used {b.get('name')}{' on ' + str(target)[:200] if target else ''}]")
    return "\n\n".join(out), title, started


IDLE = 300                    # seconds: a longer gap between two rows of a transcript is waiting, not work


def _when(ts):
    try:
        return datetime.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _span(path):
    """(first time, last time, seconds worked, rows) of a transcript: gaps longer than IDLE are not counted as work."""
    first = last = None
    worked = rows = 0
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                at = line.find('"timestamp":"')
                t = _when(line[at + 13:at + 43].split('"')[0]) if at >= 0 else None
                if t is None:
                    continue
                rows += 1
                if last is not None and 0 < t - last < IDLE:
                    worked += t - last
                first, last = first if first is not None else t, max(last or t, t)
    except OSError:
        pass
    return first, last, worked, rows


def shape(path, sid):
    """How a session ran, for Atlas's Sessions view: its turns, the minutes Claude worked, and every agent it started
    (what it was for, how long it ran, how much it did). No text of the conversation: that is the transcript's job."""
    turns, models, first_uuid, cost, results, asked = 0, [], "", {}, {}, {}
    ctx, seen, by_model, tools, compactions, out_tokens, read_tokens, new_tokens = [], set(), {}, {}, [], 0, 0, 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            kind = e.get("type")
            if kind == "cost-state":
                cost = e
            if kind == "system" and e.get("subtype") == "compact_boundary":      # the conversation was summarised to make room
                cm = e.get("compactMetadata") or {}
                compactions.append({"at": _when(e.get("timestamp")), "trigger": cm.get("trigger"), "pre": cm.get("preTokens"), "post": cm.get("postTokens")})
            if kind not in ("user", "assistant") or e.get("isSidechain"):
                continue
            first_uuid = first_uuid or e.get("uuid") or ""
            msg = e.get("message") or {}
            content = msg.get("content")
            if kind == "user" and not e.get("isMeta") and (isinstance(content, str) or any(
                    isinstance(b, dict) and b.get("type") == "text" for b in content or [])):
                turns += 1
            if kind == "assistant":
                u, mid = msg.get("usage") or {}, msg.get("id") or e.get("uuid")
                if u and mid not in seen:                      # one reply is written as several rows: count its usage once
                    seen.add(mid)
                    size = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
                    ctx.append((_when(e.get("timestamp")), size))
                    out_tokens += u.get("output_tokens") or 0
                    read_tokens += u.get("cache_read_input_tokens") or 0
                    new_tokens += (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
                    m = by_model.setdefault(msg.get("model") or "?", {"replies": 0, "out": 0})
                    m["replies"] += 1
                    m["out"] += u.get("output_tokens") or 0
                for b in content if isinstance(content, list) else []:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        tools[b.get("name") or "?"] = tools.get(b.get("name") or "?", 0) + 1
                mm = msg.get("model") or ""
                if mm and mm[0] != "<" and any(ch.isdigit() for ch in mm) and mm not in models:
                    models.append(mm)
                for b in content if isinstance(content, list) else []:
                    if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in ("Agent", "Task"):
                        asked[b.get("id")] = b.get("input") or {}
            r = e.get("toolUseResult")
            if isinstance(r, dict) and r.get("agentId"):
                results[r["agentId"]] = r
    first, last, worked, _ = _span(path)
    agents = []
    folder = os.path.join(os.path.dirname(path), sid, "subagents")
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if not (name.startswith("agent-") and name.endswith(".jsonl")):
            continue
        aid = name[6:-6]
        try:
            with open(os.path.join(folder, f"agent-{aid}.meta.json")) as f:
                meta = json.load(f)
        except (OSError, ValueError):
            meta = {}
        a0, a1, a_worked, a_rows = _span(os.path.join(folder, name))
        r, inp = results.get(aid) or {}, asked.get(meta.get("toolUseId")) or {}
        # how long it actually ran: the result's own duration if we have it, else the time it was working (idle trimmed)
        ran = int(r.get("totalDurationMs") or a_worked * 1000)
        # done unless the meta says unfinished AND we saw no result AND it was last active in the past 10 minutes
        done = bool(meta.get("finished")) or r.get("status") in ("completed", "failed", "cancelled") or (a1 is not None and time.time() - a1 > 600)
        agents.append({"id": aid, "type": meta.get("agentType") or r.get("agentType") or inp.get("subagent_type") or "agent",
                       "description": (meta.get("description") or inp.get("description") or "")[:200], "model": r.get("resolvedModel") or meta.get("model") or "",
                       "started": a0, "ms": ran, "worked_ms": int(a_worked * 1000), "tokens": r.get("totalTokens"), "tools": r.get("totalToolUseCount"), "rows": a_rows,
                       "status": "completed" if done else "running", "background": meta.get("requestShape") == "background"})
    try:
        created = os.stat(path).st_birthtime
    except (OSError, AttributeError):
        created = first
    # the context over time, thinned to at most 240 points (the fullest reply of each stretch), as [seconds from the start, tokens]
    step = max(1, -(-len(ctx) // 240))
    curve = []
    for i in range(0, len(ctx), step):
        t, size = max(ctx[i:i + step], key=lambda x: x[1])
        curve.append([int((t or first or 0) - (first or 0)), size])
    peak = max((c[1] for c in ctx), default=0)
    return {"v": 2, "turns": turns, "first": first, "last": last, "worked_ms": int(worked * 1000), "created": created, "first_uuid": first_uuid,
            "models": models[:8], "api_ms": cost.get("totalAPIDuration"), "tool_ms": cost.get("totalToolDuration"),
            "lines_added": cost.get("totalLinesAdded"), "lines_removed": cost.get("totalLinesRemoved"), "agents": agents[-300:],
            "ctx": curve, "ctx_peak": peak, "ctx_last": ctx[-1][1] if ctx else 0, "replies": len(ctx),
            "tokens": {"out": out_tokens, "cached": read_tokens, "fresh": new_tokens}, "compactions": compactions[-40:],
            "by_model": [{"model": k, **v} for k, v in sorted(by_model.items(), key=lambda kv: -kv[1]["replies"]) if k and k[0] != "<"][:8],
            "tools": [{"name": k, "n": n} for k, n in sorted(tools.items(), key=lambda kv: -kv[1])[:10]], "tool_calls": sum(tools.values())}


def backfill(cfg):
    """`orbit_hook.py --backfill`: send how every session on this Mac ran (no text), for the ones Atlas already keeps."""
    root, sent = os.path.expanduser("~/.claude/projects"), 0
    for folder in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        for name in sorted(os.listdir(os.path.join(root, folder))):
            if not name.endswith(".jsonl"):
                continue
            path, sid = os.path.join(root, folder, name), name[:-6]
            try:
                r = post(cfg, "/api/orbit/hook/claude-code", {"session_id": sid, "cwd": "-", "event": "Backfill", "shape": shape(path, sid)}, timeout=30)
            except Exception as e:
                print(f"{sid}: not sent ({type(e).__name__})")
                continue
            sent += 1 if r.get("shape") else 0
    print(f"Sent how {sent} sessions ran.")


def main():
    try:
        event = json.load(sys.stdin)
        with open(os.path.join(HOME, "config.json")) as f:
            cfg = json.load(f)
        name, cwd, sid = event.get("hook_event_name", ""), event.get("cwd") or os.getcwd(), event.get("session_id", "")
        if name == "SessionStart":
            ctx = post(cfg, "/api/orbit/hook/claude-code/start", {"cwd": cwd}, timeout=5).get("context")
            if ctx:
                print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": ctx}}))
            return
        if name == "Stop":
            try:
                with open(STATE) as f:
                    state = json.load(f)
            except (OSError, ValueError):
                state = {}
            if time.time() - state.get(sid, 0) < THROTTLE:
                return
            state = {k: v for k, v in state.items() if time.time() - v < 7 * 86400}
            state[sid] = time.time()
            with open(STATE, "w") as f:
                json.dump(state, f)
        path = event.get("transcript_path")
        if not path or not os.path.exists(path):
            return
        text, title, started = condense(path)
        if text:
            try:
                how = shape(path, sid)
            except Exception:
                how = None
            post(cfg, "/api/orbit/hook/claude-code", {"session_id": sid, "cwd": cwd, "event": name, "transcript": text[-400000:],
                                                      "title": title, "started_at": started, "shape": how}, timeout=20)
    except Exception:
        pass


if __name__ == "__main__":
    if "--backfill" in sys.argv:
        with open(os.path.join(HOME, "config.json")) as f:
            backfill(json.load(f))
    else:
        main()
'''

BRIDGE_SCRIPT = r'''#!/usr/bin/env python3
"""Orbit / Atlas connector bridge for Claude (installed by Connect Claude).

Claude starts this as a local connector and talks to it over stdin/stdout. Each message is passed to the KB Curation
server with your key and the answer is passed back. It exists because Claude's own network code may not trust the
authority that signed the server's certificate; here the certificate is checked by Python, and when Python does not
know the authority either, by curl against the system's own list. Checking is never turned off.
Config: ~/.config/orbit/config.json {"url": ..., "token": ...}
"""
import json, os, subprocess, sys, urllib.error, urllib.request

HOME = os.path.expanduser("~/.config/orbit")
AGENT = "orbit-bridge/1 (claude-code)"
use_curl = False


def send(cfg, data, timeout=120):
    """POST one JSON-RPC message (bytes) to the server's /mcp. Returns the answer's bytes (empty for a notification)."""
    global use_curl
    url = cfg["url"].rstrip("/") + "/mcp"
    if not use_curl:
        req = urllib.request.Request(url, data=data, method="POST", headers={
            "Content-Type": "application/json", "Accept": "application/json", "Authorization": "Bearer " + cfg["token"], "User-Agent": AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            raise RuntimeError("the server answered %d%s" % (e.code, ": the key was refused; create a new one in Connect Claude" if e.code in (401, 403) else ""))
        except urllib.error.URLError as e:
            if "CERTIFICATE" not in str(e).upper():
                raise RuntimeError("the server could not be reached (%s). Are you on the network or VPN it needs?" % e.reason)
            use_curl = True                                # this Python does not know the certificate's authority: curl does
    conf = os.path.join(HOME, ".curl-bridge-%d" % os.getpid())
    with os.fdopen(os.open(conf, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:      # the key never goes on a command line
        f.write('url = "%s"\nheader = "Content-Type: application/json"\nheader = "Accept: application/json"\n'
                'header = "Authorization: Bearer %s"\nuser-agent = "%s"\ndata-binary = "@-"\nsilent\nshow-error\nfail\nmax-time = %d\n'
                % (url, cfg["token"], AGENT, timeout))
    try:
        p = subprocess.run(["curl", "-K", conf], input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout + 10)
    finally:
        os.remove(conf)
    if p.returncode:
        err = p.stderr.decode(errors="replace").strip()
        raise RuntimeError(("the key was refused; create a new one in Connect Claude" if " 401" in err or " 403" in err else
                            "the server could not be reached (%s). Are you on the network or VPN it needs?" % (err or "curl failed")))
    return p.stdout


def main():
    try:
        with open(os.path.join(HOME, "config.json")) as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        cfg = None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        ids = [m.get("id") for m in (msg if isinstance(msg, list) else [msg]) if isinstance(m, dict) and m.get("id") is not None]
        try:
            if cfg is None:
                raise RuntimeError("no key is set up on this computer: run the install command from Connect Claude")
            out = send(cfg, line.encode()).strip()
            if out:
                json.loads(out)                            # only ever hand Claude JSON
                sys.stdout.write(out.decode() + "\n")
                sys.stdout.flush()
        except Exception as e:                             # tell Claude what went wrong, for each message waiting on an answer
            for i in ids:
                sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": i, "error": {"code": -32000, "message": "KB Curation connector: %s" % e}}) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
'''

INSTALL = r'''#!/usr/bin/env bash
# Orbit and Atlas for Claude Code: installs the sync hook and the connector (a local bridge) for this user.
# Usage: ORBIT_TOKEN=orb_... bash install.sh
set -euo pipefail
API="__API__"
: "${ORBIT_TOKEN:?Set ORBIT_TOKEN to a token from Orbit → Connect Claude}"
DIR="$HOME/.config/orbit"
mkdir -p "$DIR" && chmod 700 "$DIR"
umask 077
printf '{"url": "%s", "token": "%s"}\n' "$API" "$ORBIT_TOKEN" > "$DIR/config.json"
curl -fsSL "$API/api/orbit/hook/script" -o "$DIR/orbit_hook.py"
curl -fsSL "$API/api/orbit/bridge/script" -o "$DIR/orbit_bridge.py"
chmod 600 "$DIR/orbit_hook.py" "$DIR/orbit_bridge.py"
python3 - "$DIR/orbit_hook.py" <<'PY'
import json, os, shutil, sys, time
hook = sys.argv[1]
path = os.path.expanduser("~/.claude/settings.json")
os.makedirs(os.path.dirname(path), exist_ok=True)
cfg = {}
if os.path.exists(path):
    shutil.copy(path, f"{path}.bak-orbit-{int(time.time())}")
    with open(path) as f:
        cfg = json.load(f)
cmd = f"python3 {hook}"
hooks = cfg.setdefault("hooks", {})
for event, timeout in (("SessionStart", 10), ("Stop", 30), ("PreCompact", 30), ("SessionEnd", 30)):
    groups = hooks.setdefault(event, [])
    groups[:] = [g for g in groups if not any("orbit_hook.py" in (h.get("command") or "") for h in g.get("hooks", []))]
    groups.append({"hooks": [{"type": "command", "command": cmd, "timeout": timeout}]})
with open(path, "w") as f:
    json.dump(cfg, f, indent=2)
print("Claude Code hooks added to", path)
PY
# The connector runs on this computer (a small bridge that passes Claude's requests to the server with the key in
# config.json), so it works where Claude's own network code does not accept the server's certificate.
if command -v claude >/dev/null 2>&1; then
  claude mcp remove --scope user orbit >/dev/null 2>&1 || true
  claude mcp add --scope user orbit -- "$(command -v python3)" "$DIR/orbit_bridge.py" && echo "Connector added to Claude Code (start a new session to use it)"
fi
echo "Done. Turn on the folders you want synced in Orbit → Connect Claude (they appear after your next Claude Code session)."
'''
