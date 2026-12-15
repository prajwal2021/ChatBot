"""Voice on the same knowledge base: send the version the chatbot reads to an ElevenLabs voice agent.

The chat assistants read each published version from KB Curation; the phone agents kept their own copy of the
knowledge, maintained by hand in ElevenLabs. Here an admin ties a knowledge base to its ElevenLabs agent and sends
it the current version: the text goes up as one knowledge base document, takes the place of the one sent before on
the agent (documents other people attached stay), and the old one is deleted. Nothing is sent unless an admin presses
Send or switches on "send every new version".

Needs ELEVENLABS_API_KEY in the backend's .env, a key that may manage Agents (the text-to-speech key cannot)."""
from __future__ import annotations

import logging
import threading
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import chatbot_kb as cb, servicenow as sn
from .cb_docx import opener_of
from .config import ELEVENLABS_API_KEY, ELEVENLABS_API_URL
from .db import SessionLocal, get_db
from .models import CbSource, Chatbot, User, now
from .users import actor, require_admin
from .voice_models import VoiceLink

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/chatbots/{key}/voice", dependencies=[Depends(require_admin)])


class VoiceError(Exception):
    pass


def _call(method: str, path: str, **kw):
    """One ElevenLabs API call. Errors come back in words a person can act on."""
    try:
        r = httpx.request(method, f"{ELEVENLABS_API_URL}{path}", headers={"xi-api-key": ELEVENLABS_API_KEY}, timeout=120, **kw)
    except httpx.HTTPError as e:
        raise VoiceError(f"ElevenLabs can't be reached ({type(e).__name__}).")
    if r.status_code in (401, 403):
        raise VoiceError("ElevenLabs refused the key. It needs permission to manage Agents and their knowledge base.")
    if r.status_code == 404:
        raise VoiceError("ElevenLabs doesn't know that agent or document.")
    if r.status_code >= 400:
        raise VoiceError(f"ElevenLabs answered with an error ({r.status_code}): {r.text[:200]}")
    try:
        return r.json()
    except ValueError:
        return {}


def current(db: Session, bot: Chatbot):
    """(version number, items) of what the live chatbot is given: the latest release for a direct chatbot, otherwise
    the latest published chatbot KB version."""
    if bot.direct_feed:
        v = sn.latest(db, bot)
        return (v.number, cb.direct_items(v)) if v else (None, [])
    v = cb.latest(db, bot)
    return (v.number, sorted(v.items, key=lambda i: (i.get("position", 0), i["entry_id"]))) if v else (None, [])


def as_text(items: list[dict]) -> str:
    """The version as plain text, each entry under the same opening line the chatbot's document uses."""
    return "\n\n".join(f"{opener_of(it)}\n{(it.get('content') or '').strip()}" for it in items if (it.get("content") or "").strip())


def push(db: Session, bot: Chatbot, link: VoiceLink, by: str) -> VoiceLink:
    """Put the current version on the agent in place of the one sent before."""
    version, items = current(db, bot)
    text = as_text(items)
    if version is None or not text:
        raise VoiceError("Nothing is published for this chatbot yet.")
    name = f"KB Curation · {bot.name} · version {version}"
    doc = _call("POST", "/v1/convai/knowledge-base/text", json={"name": name, "text": text})
    if not doc.get("id"):
        raise VoiceError("ElevenLabs did not return the new document's id.")
    agent = _call("GET", f"/v1/convai/agents/{link.agent_id}")
    kb = list((((agent.get("conversation_config") or {}).get("agent") or {}).get("prompt") or {}).get("knowledge_base") or [])
    old = next((d for d in kb if d.get("id") == link.doc_id), None) if link.doc_id else None
    kept = [d for d in kb if d is not old]
    kept.append({"type": "text", "name": name, "id": doc["id"], "usage_mode": (old or {}).get("usage_mode") or "auto"})
    try:
        _call("PATCH", f"/v1/convai/agents/{link.agent_id}", json={"conversation_config": {"agent": {"prompt": {"knowledge_base": kept}}}})
    except VoiceError:
        try:                                              # the agent still has the old document: take the new one away again
            _call("DELETE", f"/v1/convai/knowledge-base/{doc['id']}")
        except VoiceError:
            pass
        raise
    if link.doc_id and link.doc_id != doc["id"]:
        try:
            _call("DELETE", f"/v1/convai/knowledge-base/{link.doc_id}")
        except VoiceError as e:                           # the agent already reads the new one; the old copy is only clutter
            log.warning("Voice: old document %s not deleted: %s", link.doc_id, e)
    link.doc_id, link.version, link.pushed_by, link.pushed_at, link.error = doc["id"], version, by, now(), ""
    link.agent_name = agent.get("name") or link.agent_name
    cb.record(db, bot.id, "voice_sent", by, f"Sent version {version} to the voice agent “{link.agent_name or link.agent_id}” ({len(items)} entries)")
    return link


def auto(db: Session) -> int:
    """Send a new version to every agent that asked for each one. Returns how many were sent."""
    if not ELEVENLABS_API_KEY:
        return 0
    n = 0
    for link in db.scalars(select(VoiceLink).where(VoiceLink.auto.is_(True))):
        bot = db.get(Chatbot, link.chatbot_id)
        src = db.get(CbSource, bot.id)
        version, _ = current(db, bot)
        if version is None or version == link.version or not (src and src.feed_on):    # only what the chat assistant reads too
            continue
        try:
            push(db, bot, link, "KB Curation")
            n += 1
        except VoiceError as e:
            link.error = str(e)
        db.commit()
    return n


def _schedule() -> None:
    time.sleep(90)
    while True:
        try:
            with SessionLocal() as db:
                auto(db)
        except Exception:  # noqa: BLE001
            log.exception("Voice: sending new versions")
        time.sleep(300)


def start_background() -> None:
    """Every five minutes: send a new version to the agents that asked for each one. Only with a key set."""
    if ELEVENLABS_API_KEY:
        threading.Thread(target=_schedule, name="voice", daemon=True).start()


# ── routes (admins) ────────────────────────────────────────────────────────────

def _bot(db: Session, key: str) -> Chatbot:
    bot = db.scalar(select(Chatbot).where(Chatbot.key == key))
    if not bot:
        raise HTTPException(404, "Knowledge base not found")
    return bot


def state(db: Session, bot: Chatbot) -> dict:
    link = db.get(VoiceLink, bot.id)
    version, items = current(db, bot)
    return {"available": bool(ELEVENLABS_API_KEY), "published_version": version, "entries": len(items), "chars": len(as_text(items)),
            "link": None if link is None else {"agent_id": link.agent_id, "agent_name": link.agent_name, "version": link.version, "auto": link.auto,
                                                "pushed_by": link.pushed_by, "pushed_at": link.pushed_at, "error": link.error,
                                                "behind": version is not None and link.version != version}}


def _guard(fn, *a):
    if not ELEVENLABS_API_KEY:
        raise HTTPException(503, "ElevenLabs isn't set up here: add ELEVENLABS_API_KEY (a key that may manage Agents) to the backend's .env.")
    try:
        return fn(*a)
    except VoiceError as e:
        raise HTTPException(502, str(e))


@router.get("")
def get_state(key: str, db: Session = Depends(get_db)):
    return state(db, _bot(db, key))


@router.get("/agents")
def agents(key: str, db: Session = Depends(get_db)):
    """The ElevenLabs agents the key can see, to pick from."""
    _bot(db, key)
    data = _guard(_call, "GET", "/v1/convai/agents")
    return [{"agent_id": a.get("agent_id"), "name": a.get("name") or a.get("agent_id")} for a in data.get("agents") or []]


class LinkBody(BaseModel):
    agent_id: str = Field(min_length=3, max_length=80)
    auto: bool = False


@router.put("")
def set_link(key: str, b: LinkBody, who: str = Depends(actor), db: Session = Depends(get_db)):
    """Tie this knowledge base to a voice agent (checked with ElevenLabs), or change whether new versions go on their own."""
    bot = _bot(db, key)
    agent = _guard(_call, "GET", f"/v1/convai/agents/{b.agent_id.strip()}")
    link = db.get(VoiceLink, bot.id)
    if link is None:
        link = VoiceLink(chatbot_id=bot.id, agent_id=b.agent_id.strip())
        db.add(link)
    elif link.agent_id != b.agent_id.strip():              # another agent: what was sent to the old one stays there
        link.agent_id, link.doc_id, link.version, link.pushed_at, link.pushed_by = b.agent_id.strip(), None, None, None, ""
    link.agent_name, link.auto, link.error = agent.get("name") or "", b.auto, ""
    cb.record(db, bot.id, "voice_linked", who, f"Tied the voice agent “{link.agent_name or link.agent_id}” to this knowledge base"
              + (" (every new version is sent)" if b.auto else ""))
    db.commit()
    return state(db, bot)


@router.delete("")
def remove_link(key: str, who: str = Depends(actor), db: Session = Depends(get_db)):
    """Stop sending. The document already on the agent stays there until someone removes it in ElevenLabs."""
    bot = _bot(db, key)
    link = db.get(VoiceLink, bot.id)
    if link is not None:
        cb.record(db, bot.id, "voice_unlinked", who, f"Untied the voice agent “{link.agent_name or link.agent_id}”")
        db.delete(link)
        db.commit()
    return state(db, bot)


@router.post("/send")
def send(key: str, who: str = Depends(actor), db: Session = Depends(get_db)):
    bot = _bot(db, key)
    link = db.get(VoiceLink, bot.id)
    if link is None:
        raise HTTPException(400, "Choose the voice agent first.")
    try:
        _guard(push, db, bot, link, who)
    except HTTPException as e:
        db.rollback()
        link = db.get(VoiceLink, bot.id)
        link.error = str(e.detail)
        db.commit()
        raise
    db.commit()
    return state(db, bot)
