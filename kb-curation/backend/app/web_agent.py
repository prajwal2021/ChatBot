"""Spin up a web chatbot for a knowledge base.

A knowledge base made in KB Curation can get its own chatbot here: a name, a greeting, what it covers and how people
reach a person. It is linked to the knowledge base it was made in: it answers from that knowledge base's latest release
(or its published chatbot KB), sent through the same feed the built-in chatbots read. The chatbot server asks for the
list (GET /api/chatbot-feed, with the feed token) every minute and serves each one at /chatbot/chat/<key>, so a new
chatbot needs no code change and no restart.

The three chatbots built into the chatbot server (TTU Online, K-12, LMS) keep their own settings there; this page only
shows their state.
"""
from __future__ import annotations

import os
import re
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import chatbot_kb as cb, servicenow as sn
from .cb_api import admin_bot, feed_auth, get_bot
from .config import CHATBOT_FEED_TOKEN, SUPPORT_SITE_URL
from .db import get_db
from .models import Activity, CbSource, Chatbot, SnArticle, SnCategory, User, WebAgent
from .users import actor, current_user, manages

router = APIRouter(dependencies=[Depends(current_user)])
feed = APIRouter()   # for the chatbot server, guarded by the feed token

# Chatbots whose settings live in the chatbot server's code (vectors/agents_config.py): never redefined from here.
BUILTIN = {k.strip() for k in os.getenv("BUILTIN_CHATBOTS", "k12,ttu-online,lms").split(",") if k.strip()}
# A knowledge base up to this size is handed to the model whole with every question (best answers); a larger one is
# answered from the articles its best-matching passages come from, as the LMS chatbot is.
FULL_KB_MAX_CHARS = int(os.getenv("WEB_AGENT_FULL_KB_MAX_CHARS", "400000"))
MAX_SUGGESTIONS = 4


def public_url(key: str) -> str | None:
    """Where people chat with it. CHATBOT_PUBLIC_URL, else the chatbot app on the same host as the support site."""
    base = os.getenv("CHATBOT_PUBLIC_URL", "").strip().rstrip("/")
    if not base and SUPPORT_SITE_URL:
        u = urlparse(SUPPORT_SITE_URL)
        base = f"{u.scheme}://{u.netloc}/chatbot"
    return f"{base}/chat/{key}" if base else None


def chat_link(db: Session, bot: Chatbot) -> str | None:
    """The address people chat at, when this knowledge base has a chatbot: one built into the chatbot server, or a
    web chatbot set up here and turned on."""
    if bot.key not in BUILTIN and not db.scalar(select(WebAgent.enabled).where(WebAgent.chatbot_id == bot.id)):
        return None
    return public_url(bot.key)


# ── what the chatbot is told ──────────────────────────────────────────────────

def guardrails(bot: Chatbot, a: WebAgent) -> str:
    """Its rules, written from what the person filled in, in the shape of the built-in chatbots' rules."""
    name = a.display_name.strip()
    covers = a.covers.strip().rstrip(".")
    parts = [f"You are the {name} assistant for Texas Tech University.",
             f"You help people with {covers[0].lower() + covers[1:]}." if covers else f"You answer questions about {bot.name}.",
             f"Only answer questions about {name}, using the knowledge base.",
             "Use the full conversation history to resolve follow-up references before deciding scope.",
             f"Only if the topic is genuinely unrelated to {name} and cannot be understood from the conversation history, "
             "politely say that is outside your scope and suggest an appropriate general source.",
             "Never call a reference to an earlier assistant response out of scope."]
    contact = [x for x in (a.contact_phone.strip() and f"phone {a.contact_phone.strip()}", a.contact_email.strip() and f"email {a.contact_email.strip()}",
                           a.contact_url.strip()) if x]
    parts.append(f"When relevant, use this contact information: {', '.join(contact)}." if contact
                 else "Only give contact details that appear in the knowledge base.")
    return " ".join(parts)


_STOP = {"about", "after", "again", "also", "and", "are", "for", "from", "have", "help", "how", "into", "more", "other",
         "that", "the", "their", "them", "then", "there", "this", "texas", "tech", "university", "what", "when", "where",
         "which", "with", "your", "you", "assistant", "chatbot", "knowledge", "base", "general", "questions"}


def scope_words(db: Session, bot: Chatbot, a: WebAgent) -> list[str]:
    """Words that say a question is about this chatbot's subject: from its names, what it covers and its categories."""
    text = " ".join([bot.name, a.display_name, a.covers] + list(db.scalars(select(SnCategory.name).where(SnCategory.chatbot_id == bot.id))))
    out: list[str] = []
    for w in re.findall(r"[a-z][a-z0-9+\-]{3,}", text.lower()):
        if w not in _STOP and w not in out:
            out.append(w)
    return out[:40]


def _feeds_from(db: Session, bot: Chatbot):
    """The version the chatbot reads and its size: the latest release (direct) or the latest chatbot KB version."""
    if bot.direct_feed:
        v = sn.latest(db, bot)
        items = cb.direct_items(v) if v else []
    else:
        v = cb.latest(db, bot)
        items = list(v.items) if v else []
    return v, sum(len(i.get("title") or "") + len(i.get("content") or "") for i in items), len(items)


def agent_config(db: Session, bot: Chatbot, a: WebAgent) -> dict:
    """One chatbot as the chatbot server reads it (vectors/main.py, dynamic agents)."""
    _, size, _ = _feeds_from(db, bot)
    return {"key": bot.key, "display_name": a.display_name, "description": bot.description or a.tagline, "tagline": a.tagline,
            "greeting": a.greeting, "guardrails": guardrails(bot, a), "scope_words": scope_words(db, bot, a),
            "contact": {k: v for k, v in (("phone", a.contact_phone), ("email", a.contact_email), ("url", a.contact_url)) if v.strip()},
            "suggestions": [s for s in a.suggestions or [] if s.strip()][:MAX_SUGGESTIONS], "kb_chars": size,
            "full_kb": size <= FULL_KB_MAX_CHARS, "updated_at": a.updated_at.isoformat() if a.updated_at else None}


# ── turning it on ─────────────────────────────────────────────────────────────

def link(db: Session, bot: Chatbot, who: str, force: bool = False) -> bool:
    """Point the live chatbot at this knowledge base, if there is something to read. Without force, a switch someone
    turned off on purpose stays off."""
    v, _, _ = _feeds_from(db, bot)
    src = db.get(CbSource, bot.id)
    if src and src.feed_on:
        return True
    if v is None or not CHATBOT_FEED_TOKEN or (not force and _turned_off(db, bot)):
        return False
    cb.set_feed(db, bot, True, who)
    return True


def _turned_off(db: Session, bot: Chatbot) -> bool:
    last = db.scalar(select(Activity).where(Activity.chatbot_id == bot.id, Activity.action == "feed").order_by(Activity.id.desc()).limit(1))
    return bool(last and last.detail and last.detail.get("on") is False)


def after_release(db: Session, bot: Chatbot, who: str) -> None:
    """A knowledge base with a chatbot gets it linked at its first release (called by the release and publish steps)."""
    a = db.scalar(select(WebAgent).where(WebAgent.chatbot_id == bot.id))
    if a and a.enabled and bot.key not in BUILTIN:
        try:
            link(db, bot, who)
        except cb.CbError:
            pass


# ── API ────────────────────────────────────────────────────────────────────────

class AgentIn(BaseModel):
    display_name: str = Field(min_length=2, max_length=120)
    tagline: str = Field(default="", max_length=300)
    greeting: str = Field(default="", max_length=600)
    covers: str = Field(default="", max_length=1200)
    contact_phone: str = Field(default="", max_length=40)
    contact_email: str = Field(default="", max_length=160)
    contact_url: str = Field(default="", max_length=500)
    suggestions: list[str] = Field(default_factory=list, max_length=MAX_SUGGESTIONS)
    enabled: bool = True


def agent_dict(a: WebAgent | None) -> dict | None:
    if a is None:
        return None
    return {"display_name": a.display_name, "tagline": a.tagline, "greeting": a.greeting, "covers": a.covers, "contact_phone": a.contact_phone,
            "contact_email": a.contact_email, "contact_url": a.contact_url, "suggestions": a.suggestions or [], "enabled": a.enabled,
            "created_by": a.created_by, "created_at": a.created_at, "updated_at": a.updated_at}


def state(db: Session, bot: Chatbot, user: User | None = None) -> dict:
    """Each step from knowledge base to live chatbot, and where this one stands."""
    from .chat_test import freshness                         # asks the chatbot server what it has loaded

    a = db.scalar(select(WebAgent).where(WebAgent.chatbot_id == bot.id))
    v, size, entries = _feeds_from(db, bot)
    published = db.scalar(select(func.count()).select_from(SnArticle).where(SnArticle.chatbot_id == bot.id,
                                                                            SnArticle.status.in_(("published", "pending_retirement"))))
    src = db.get(CbSource, bot.id)
    fresh = freshness(db, bot) if (a and a.enabled) or bot.key in BUILTIN else None
    live = bool(fresh and fresh.get("chatbot_version") is not None)
    return {"key": bot.key, "name": bot.name, "builtin": bot.key in BUILTIN, "direct": bool(bot.direct_feed), "agent": agent_dict(a),
            "feed_ready": bool(CHATBOT_FEED_TOKEN), "feed_on": bool(src and src.feed_on), "published": published or 0,
            "version": v.number if v else None, "entries": entries, "kb_chars": size, "full_kb": size <= FULL_KB_MAX_CHARS,
            "url": public_url(bot.key), "live": live, "freshness": fresh, "is_admin": bool(user and manages(user, bot.id))}


@router.get("/api/chatbots/{key}/web-agent")
def get_state(bot: Chatbot = Depends(get_bot), user: User = Depends(current_user), db: Session = Depends(get_db)):
    return state(db, bot, user)


@router.put("/api/chatbots/{key}/web-agent")
def save(b: AgentIn, bot: Chatbot = Depends(admin_bot), who: str = Depends(actor), user: User = Depends(current_user),
         db: Session = Depends(get_db)):
    if bot.key in BUILTIN:
        raise HTTPException(400, f"{bot.name} has a chatbot built into the chatbot server already; its settings are changed there.")
    if b.contact_email.strip() and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", b.contact_email.strip()):
        raise HTTPException(400, "That email address doesn't look right.")
    if b.contact_url.strip() and not re.match(r"https?://\S+$", b.contact_url.strip()):
        raise HTTPException(400, "The web address should start with https://.")
    a = db.scalar(select(WebAgent).where(WebAgent.chatbot_id == bot.id))
    new = a is None
    if new:
        a = WebAgent(chatbot_id=bot.id, created_by=who)
        db.add(a)
    was_on = bool(a.enabled) and not new
    for f in ("display_name", "tagline", "greeting", "covers", "contact_phone", "contact_email", "contact_url"):
        setattr(a, f, getattr(b, f).strip())
    a.suggestions = [s.strip()[:200] for s in b.suggestions if s.strip()][:MAX_SUGGESTIONS]
    a.enabled = b.enabled
    summary = (f"Created the web chatbot “{a.display_name}”, answering from this knowledge base" if new
               else f"Turned the web chatbot “{a.display_name}” {'on' if b.enabled else 'off'}" if was_on != b.enabled
               else f"Changed the web chatbot “{a.display_name}”")
    db.add(Activity(chatbot_id=bot.id, area="chatbot", action="web_agent", actor=who, summary=summary, detail={"enabled": b.enabled, "new": new}))
    db.commit()
    if b.enabled:
        try:
            link(db, bot, who, force=True)
        except cb.CbError:
            pass                                             # nothing released yet: linked at the first release
    return state(db, bot, user)


@feed.get("/api/chatbot-feed", dependencies=[Depends(feed_auth)])
def feed_agents(db: Session = Depends(get_db)):
    """For the chatbot server: every web chatbot that is on, with what it needs to answer. The built-in ones are left
    out (their settings are in the chatbot server's code)."""
    rows = db.execute(select(WebAgent, Chatbot).join(Chatbot, Chatbot.id == WebAgent.chatbot_id)
                      .where(WebAgent.enabled.is_(True)).order_by(Chatbot.id)).all()
    return {"agents": [agent_config(db, bot, a) for a, bot in rows if bot.key not in BUILTIN]}
