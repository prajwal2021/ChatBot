"""The public support site: each knowledge base's published articles for parents, students and staff, with search,
Helpful yes / no, public comments, "not helpful" feedback and a help form; and the SMEs' inbox for all of it.

What visitors see: only articles an SME ticked "Show on support site", while they are published (or pending
retirement) and not Internal only, as approved: a change in review shows only once it is published. The whole site
is off until an admin turns it on for the knowledge base.
Visitors don't sign in. Comments are public on the article; their email address never is. Requests and "not helpful"
feedback are seen only by the SMEs (and, for a request, by the visitor on its private status page)."""
from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, load_only

from .db import get_db
from .models import Chatbot, SnArticle, SnArticleEvent, SnCategory, SpFeedback, SpReply, SpStat, User, now
from .servicenow import INTERNAL
from .users import actor, allowed_cats, current_user, fits, manages

public = APIRouter()                                          # no sign-in: the support site itself
router = APIRouter(dependencies=[Depends(current_user)])      # the SMEs' side, inside KB Curation

SHOWN = ("published", "pending_retirement")                   # still published, so still shown
KINDS = ("comment", "feedback", "request")
REASONS = ("Inaccurate or out of date", "Missing information", "Hard to follow", "Not what I was looking for", "Something else")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


# ── visitors: who is sending, and how often ──

def visitor(request: Request) -> str:
    """A hash of the visitor's address (nginx sets X-Real-IP), for rate limits and one vote each. Never stored in clear."""
    ip = (request.headers.get("x-real-ip") or "").strip() or (request.client.host if request.client else "")
    return hashlib.sha256(f"kbc-support|{ip}".encode()).hexdigest()[:32]


_hits: dict[str, deque] = defaultdict(deque)
_seen: dict[str, float] = {}
_lock = threading.Lock()
LIMITS = {"comment": (5, 600), "request": (3, 600), "feedback": (10, 600), "followup": (10, 600)}   # n per seconds


def _limit(kind: str, who: str) -> None:
    n, window = LIMITS[kind]
    t = time.monotonic()
    with _lock:
        q = _hits[f"{kind}|{who}"]
        while q and t - q[0] > window:
            q.popleft()
        if len(q) >= n:
            raise HTTPException(429, "You've sent a few of these in a short time. Please wait a few minutes and try again.")
        q.append(t)


def _once(key: str, seconds: int) -> bool:
    """True the first time `key` is seen within `seconds`: one view or one vote per visitor and article."""
    t = time.monotonic()
    with _lock:
        if len(_seen) > 200_000:                              # keep memory bounded
            for k in [k for k, v in _seen.items() if t - v > 86400]:
                _seen.pop(k, None)
        if key in _seen and t - _seen[key] < seconds:
            return False
        _seen[key] = t
        return True


# ── what the site shows ──

def _bot(db: Session, key: str) -> Chatbot:
    bot = db.scalar(select(Chatbot).where(Chatbot.key == key))
    if not bot or not bot.support_on:
        raise HTTPException(404, "This support site isn't available.")
    return bot


def _articles(db: Session, bot: Chatbot) -> list[SnArticle]:
    rows = db.scalars(select(SnArticle).options(load_only(SnArticle.id, SnArticle.number, SnArticle.title, SnArticle.content, SnArticle.labels,
                                                          SnArticle.category_id, SnArticle.keywords, SnArticle.sn_updated, SnArticle.created_at,
                                                          SnArticle.status, SnArticle.chatbot_id))
                      .where(SnArticle.chatbot_id == bot.id, SnArticle.status.in_(SHOWN), SnArticle.content.is_not(None),
                             SnArticle.support_shown.is_(True)))
    return [a for a in rows if INTERNAL not in (a.labels or []) and (a.title or "").strip()]


def visible(a: SnArticle) -> bool:
    """True when visitors may read this article (given the site is on)."""
    return a.support_shown and a.status in SHOWN and a.content is not None and INTERNAL not in (a.labels or []) and bool((a.title or "").strip())


def _shown(db: Session, bot: Chatbot, aid: int) -> SnArticle:
    a = db.get(SnArticle, aid)
    if not a or a.chatbot_id != bot.id or not visible(a):
        raise HTTPException(404, "This article isn't available. It may have been retired or moved.")
    return a


def _cats(db: Session, bot: Chatbot) -> dict[int, SnCategory]:
    return {c.id: c for c in db.scalars(select(SnCategory).where(SnCategory.chatbot_id == bot.id))}


def _stats(db: Session, ids) -> dict[int, SpStat]:
    ids = list(ids)
    return {s.article_id: s for s in db.scalars(select(SpStat).where(SpStat.article_id.in_(ids)))} if ids else {}


TEXT_CHANGES = ("edited", "ai_update", "proposed_new", "created", "servicenow_changed")   # someone or something changed the words


def _updated(db: Session, ids) -> dict[int, tuple[datetime, str | None]]:
    """When the words visitors read last changed, and who published that change: the first publish after the latest
    text change made in KB Curation (a publish that changed nothing, like the first one after the import, doesn't
    count). Articles never edited here keep ServiceNow's own updated date (see _when)."""
    ids = list(ids)
    if not ids:
        return {}
    events = db.execute(select(SnArticleEvent.article_id, SnArticleEvent.action, SnArticleEvent.actor, SnArticleEvent.created_at)
                        .where(SnArticleEvent.article_id.in_(ids), SnArticleEvent.action.in_(TEXT_CHANGES + ("published",)))
                        .order_by(SnArticleEvent.article_id, SnArticleEvent.id)).all()
    out: dict[int, tuple[datetime, str | None]] = {}
    changed: dict[int, bool] = {}
    for aid, action, who, at in events:
        if action in TEXT_CHANGES:
            changed[aid] = True
        elif changed.get(aid):                                     # the publish that put the change in front of visitors
            out[aid], changed[aid] = (at, who if who not in ("system", "AI") else None), False
    return out


def _when(a: SnArticle, upd: dict) -> datetime | str:
    if a.id in upd:
        return upd[a.id][0]
    if a.sn_updated and re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", a.sn_updated):
        return a.sn_updated.replace(" ", "T") + "Z"            # ServiceNow's UTC time, in a form every browser reads
    return a.created_at


PLAIN = [(re.compile(r"!\[[^\]]*\]\([^)]*\)"), ""), (re.compile(r"\[([^\]]+)\]\([^)]*\)"), r"\1"), (re.compile(r"^#+\s*|\*\*|^\s*[-*]\s+|^\s*\d+\.\s+", re.M), ""),
         (re.compile(r"\s+\|\s+"), " "), (re.compile(r"\s+"), " ")]


def plain(text: str) -> str:
    for rx, to in PLAIN:
        text = rx.sub(to, text)
    return text.strip()


def snippet(text: str, terms: list[str] | None = None, size: int = 220) -> str:
    t = plain(text or "")
    start = 0
    if terms:
        low = t.lower()
        hits = [low.find(w) for w in terms if low.find(w) >= 0]
        if hits:
            start = max(0, min(hits) - 60)
            while start > 0 and t[start - 1] != " ":
                start -= 1
    out = t[start:start + size].strip()
    return ("…" if start else "") + out + ("…" if start + size < len(t) else "")


def _card(a: SnArticle, st: dict, upd: dict, cats: dict, terms: list[str] | None = None) -> dict:
    s = st.get(a.id)
    c = cats.get(a.category_id)
    return {"id": a.id, "number": a.number, "title": a.title, "snippet": snippet(a.content or "", terms), "category": c.name if c else None,
            "category_id": a.category_id, "views": s.views if s else 0, "helpful": s.helpful if s else 0, "not_helpful": s.not_helpful if s else 0,
            "updated": _when(a, upd)}


def _tree(cats: dict[int, SnCategory], counts: dict[int, int]) -> list[dict]:
    """Categories that hold something visitors can read (counting subcategories), nested, in ServiceNow's order."""
    kids: dict[int | None, list[SnCategory]] = defaultdict(list)
    for c in cats.values():
        kids[c.parent_id if c.parent_id in cats else None].append(c)
    total: dict[int, int] = {}

    def count(c: SnCategory, seen: frozenset = frozenset()) -> int:
        if c.id in seen:
            return 0
        if c.id not in total:
            total[c.id] = counts.get(c.id, 0) + sum(count(k, seen | {c.id}) for k in kids.get(c.id, []))
        return total[c.id]

    def build(parent: int | None, seen: frozenset = frozenset()) -> list[dict]:
        out = []
        for c in sorted(kids.get(parent, []), key=lambda c: (c.position, c.name.lower())):
            if c.id in seen or count(c) == 0:
                continue
            out.append({"id": c.id, "name": c.name, "count": count(c), "children": build(c.id, seen | {c.id})})
        return out
    return build(None)


def _crumbs(cats: dict[int, SnCategory], cid: int | None) -> list[dict]:
    out, seen = [], set()
    while cid in cats and cid not in seen:
        seen.add(cid)
        out.append({"id": cid, "name": cats[cid].name})
        cid = cats[cid].parent_id
    return out[::-1]


def _under(cats: dict[int, SnCategory], cid: int) -> set[int]:
    kids: dict[int | None, list[int]] = defaultdict(list)
    for c in cats.values():
        kids[c.parent_id].append(c.id)
    out, todo = set(), [cid]
    while todo:
        x = todo.pop()
        if x not in out:
            out.add(x)
            todo.extend(kids.get(x, []))
    return out


def _topics(cats: dict[int, SnCategory], counts: dict[int, int]) -> list[str]:
    return [c["name"] for c in _tree(cats, counts)] + ["Something else"]


@public.get("/api/support/{key}")
def home(key: str, db: Session = Depends(get_db)):
    bot = _bot(db, key)
    arts = _articles(db, bot)
    cats, st, upd = _cats(db, bot), _stats(db, (a.id for a in arts)), _updated(db, (a.id for a in arts))
    counts: dict[int, int] = defaultdict(int)
    for a in arts:
        counts[a.category_id] += 1
    cards = [_card(a, st, upd, cats) for a in arts]
    every: dict[int, int] = defaultdict(int)                   # topics for the help form: any main category with published articles
    for cid, labels in db.execute(select(SnArticle.category_id, SnArticle.labels).where(SnArticle.chatbot_id == bot.id, SnArticle.status.in_(SHOWN))):
        if INTERNAL not in (labels or []):
            every[cid] += 1
    viewed = sorted(cards, key=lambda c: (-c["views"], c["title"].lower()))[:6]
    useful = sorted([c for c in cards if c["helpful"]], key=lambda c: (-(c["helpful"] - c["not_helpful"]), -c["helpful"], -c["views"]))[:6]
    recent = sorted(cards, key=lambda c: str(c["updated"]), reverse=True)[:6]
    return {"key": bot.key, "name": bot.name, "description": bot.description, "total": len(arts), "categories": _tree(cats, counts),
            "most_viewed": viewed, "most_useful": useful or viewed, "recent": recent, "topics": _topics(cats, every), "reasons": REASONS}


@public.get("/api/support/{key}/categories/{cid}")
def category(key: str, cid: int, page: int = 1, db: Session = Depends(get_db)):
    bot = _bot(db, key)
    cats = _cats(db, bot)
    if cid not in cats:
        raise HTTPException(404, "This category isn't available.")
    arts = _articles(db, bot)
    counts: dict[int, int] = defaultdict(int)
    for a in arts:
        counts[a.category_id] += 1
    under = _under(cats, cid)
    mine = sorted([a for a in arts if a.category_id in under], key=lambda a: (a.category_id != cid, (a.title or "").lower()))
    if not mine:
        raise HTTPException(404, "This category has no articles yet.")
    size, page = 20, max(1, page)
    shown = mine[(page - 1) * size: page * size]
    st, upd = _stats(db, (a.id for a in shown)), _updated(db, (a.id for a in shown))
    sub = next((n for n in _walk(_tree(cats, counts)) if n["id"] == cid), {"children": []})
    return {"name": bot.name, "category": {"id": cid, "name": cats[cid].name, "crumbs": _crumbs(cats, cid)},
            "children": [{"id": k["id"], "name": k["name"], "count": k["count"]} for k in sub["children"]],
            "articles": [_card(a, st, upd, cats) for a in shown], "total": len(mine), "page": page, "pages": max(1, -(-len(mine) // size)),
            "tree": _tree(cats, counts)}


def _walk(nodes: list[dict]):
    for n in nodes:
        yield n
        yield from _walk(n["children"])


def _score(a: SnArticle, terms: list[str], phrase: str) -> float:
    title, body = (a.title or "").lower(), plain(a.content or "").lower()
    keys = " ".join(a.keywords or []).lower()
    num = (a.number or "").lower()
    if phrase == num:
        return 1000
    s, found = 0.0, 0
    for w in terms:
        s += 8 * title.count(w) + 4 * keys.count(w) + min(body.count(w), 6)
        found += w in title or w in body or w in keys
    if found == 0 or found * 2 < len(terms):                 # most of the words must appear somewhere
        return 0
    s += 20 * found                                           # more of the words found ranks higher
    if len(terms) > 1 and phrase in title:
        s += 25
    elif len(terms) > 1 and phrase in body:
        s += 8
    return s * (0.6 if a.status == "pending_retirement" else 1)      # on its way out: below current articles


STOP = {"a", "an", "and", "the", "to", "of", "in", "for", "on", "is", "are", "how", "do", "i", "my", "can", "what", "where", "with", "it", "be", "or"}


@public.get("/api/support/{key}/search")
def search(key: str, q: str = "", category: int | None = None, page: int = 1, db: Session = Depends(get_db)):
    bot = _bot(db, key)
    phrase = " ".join(q.lower().split())[:200]
    terms = [w for w in re.findall(r"[a-z0-9][a-z0-9'’\-]*", phrase) if w not in STOP] or re.findall(r"[a-z0-9]+", phrase)
    cats = _cats(db, bot)
    arts = _articles(db, bot)
    counts: dict[int, int] = defaultdict(int)
    for a in arts:
        counts[a.category_id] += 1
    if category is not None and category in cats:
        under = _under(cats, category)
        arts = [a for a in arts if a.category_id in under]
    scored = sorted(((s, a) for a in arts if terms and (s := _score(a, terms, phrase)) > 0), key=lambda x: (-x[0], (x[1].title or "").lower()))
    size, page = 20, max(1, page)
    shown = [a for _, a in scored[(page - 1) * size: page * size]]
    st, upd = _stats(db, (a.id for a in shown)), _updated(db, (a.id for a in shown))
    return {"name": bot.name, "q": q, "terms": terms, "total": len(scored), "page": page, "pages": max(1, -(-len(scored) // size)),
            "results": [_card(a, st, upd, cats, terms) for a in shown], "categories": _tree(cats, counts)}


def _public_comments(db: Session, aid: int) -> list[dict]:
    rows = list(db.scalars(select(SpFeedback).where(SpFeedback.article_id == aid, SpFeedback.kind == "comment", SpFeedback.hidden.is_(False))
                           .order_by(SpFeedback.id)))
    replies = defaultdict(list)
    for r in db.scalars(select(SpReply).where(SpReply.feedback_id.in_([f.id for f in rows]), SpReply.public.is_(True)).order_by(SpReply.id)) if rows else []:
        replies[r.feedback_id].append({"author": r.author, "body": r.body, "created_at": r.created_at, "from_visitor": r.from_visitor})
    return [{"id": f.id, "name": f.name, "body": f.body, "created_at": f.created_at, "addressed": f.status == "addressed",
             "replies": replies.get(f.id, [])} for f in rows]


@public.get("/api/support/{key}/articles/{aid}")
def article(key: str, aid: int, db: Session = Depends(get_db)):
    bot = _bot(db, key)
    a = _shown(db, bot, aid)
    cats = _cats(db, bot)
    upd = _updated(db, [a.id])
    s = _stats(db, [a.id]).get(a.id)
    arts = _articles(db, bot)
    near = [x for x in arts if x.category_id == a.category_id and x.id != a.id][:6]
    st = _stats(db, [x.id for x in arts])
    useful = sorted([x for x in arts if x.id != a.id], key=lambda x: (-(st[x.id].helpful if x.id in st else 0), -(st[x.id].views if x.id in st else 0)))[:5]
    upd_all = _updated(db, [x.id for x in near + useful])
    return {"name": bot.name, "id": a.id, "number": a.number, "title": a.title, "content": a.content, "keywords": a.keywords or [],
            "crumbs": _crumbs(cats, a.category_id), "updated": _when(a, upd), "revised_by": upd.get(a.id, (None, None))[1],
            "views": s.views if s else 0, "helpful": s.helpful if s else 0, "not_helpful": s.not_helpful if s else 0,
            "retiring": a.status == "pending_retirement", "comments": _public_comments(db, a.id),
            "related": [_card(x, st, upd_all, cats) for x in near], "most_useful": [_card(x, st, upd_all, cats) for x in useful], "reasons": REASONS}


def _stat(db: Session, aid: int) -> SpStat:
    s = db.get(SpStat, aid)
    if s is None:
        s = SpStat(article_id=aid, views=0, helpful=0, not_helpful=0)
        db.add(s)
        db.flush()
    return s


@public.post("/api/support/{key}/articles/{aid}/view")
def view(key: str, aid: int, request: Request, db: Session = Depends(get_db)):
    bot = _bot(db, key)
    _shown(db, bot, aid)
    if _once(f"view|{aid}|{visitor(request)}", 3600):          # one view per visitor and article an hour
        _stat(db, aid).views += 1
        db.commit()
    return {"ok": True}


class HelpfulIn(BaseModel):
    helpful: bool


@public.post("/api/support/{key}/articles/{aid}/helpful")
def helpful(key: str, aid: int, b: HelpfulIn, request: Request, db: Session = Depends(get_db)):
    bot = _bot(db, key)
    _shown(db, bot, aid)
    s = _stat(db, aid)
    if _once(f"vote|{aid}|{visitor(request)}", 86400):         # one vote per visitor and article a day
        if b.helpful:
            s.helpful += 1
        else:
            s.not_helpful += 1
    db.commit()
    return {"helpful": s.helpful, "not_helpful": s.not_helpful}


class FeedbackIn(BaseModel):
    reason: str = Field(max_length=80)
    comment: str = Field(default="", max_length=3000)
    name: str = Field(default="", max_length=80)
    email: str = Field(default="", max_length=160)
    website: str = ""                                          # left empty by people; filled in by bots


class CommentIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=3, max_length=160)
    body: str = Field(min_length=2, max_length=3000)
    website: str = ""


class RequestIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=3, max_length=160)
    phone: str = Field(default="", max_length=40)
    topic: str = Field(min_length=1, max_length=80)
    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=5, max_length=6000)
    article_id: int | None = None
    website: str = ""


def _clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s or "").strip()


def _email(e: str) -> str:
    e = _clean(e).lower()
    if not EMAIL.match(e):
        raise HTTPException(400, "Please enter a valid email address, so the team can reply to you.")
    return e


def _new(db: Session, bot: Chatbot, kind: str, who: str, **f) -> SpFeedback:
    item = SpFeedback(chatbot_id=bot.id, kind=kind, token=secrets.token_urlsafe(24), visitor=who, **f)
    db.add(item)
    db.flush()
    item.ref = f"{re.sub(r'[^A-Z0-9]', '', bot.key.upper())[:6]}-{item.id:05d}"
    from . import notices                                  # the bell, for the article's owner or the KB's people
    a = db.get(SnArticle, item.article_id) if item.article_id else None
    what = {"comment": "commented on", "feedback": "said this didn't help:", "request": "asked for help:"}[kind]
    notices.send(db, notices.for_article(db, a, bot.id), f"visitor_{kind}",
                 f"{item.name or 'A visitor'} {what} {(a.title if a and kind != 'request' else item.subject) or bot.name}"[:300],
                 (item.body or "")[:400], f"/{bot.key}/feedback")
    return item


def _bot_trap(website: str) -> bool:
    return bool(website.strip())


@public.post("/api/support/{key}/articles/{aid}/feedback")
def feedback(key: str, aid: int, b: FeedbackIn, request: Request, db: Session = Depends(get_db)):
    """Why an article wasn't helpful. Only the SMEs see it."""
    bot = _bot(db, key)
    a = _shown(db, bot, aid)
    who = visitor(request)
    if _bot_trap(b.website):
        return {"ok": True}
    _limit("feedback", who)
    reason = b.reason if b.reason in REASONS else "Something else"
    email = _email(b.email) if b.email.strip() else ""
    _new(db, bot, "feedback", who, article_id=a.id, name=_clean(b.name)[:80] or "Anonymous", email=email, topic=reason,
         subject=f"Not helpful: {a.title}"[:200], body=_clean(b.comment))
    db.commit()
    return {"ok": True}


@public.post("/api/support/{key}/articles/{aid}/comments")
def comment(key: str, aid: int, b: CommentIn, request: Request, db: Session = Depends(get_db)):
    """A public comment or question on an article. It shows on the article right away; SMEs answer or hide it."""
    bot = _bot(db, key)
    a = _shown(db, bot, aid)
    who = visitor(request)
    if _bot_trap(b.website):
        return {"ok": True, "comment": None}
    _limit("comment", who)
    body = _clean(b.body)
    if len(re.findall(r"https?://", body)) > 2:
        raise HTTPException(400, "Please include at most two links in a comment.")
    f = _new(db, bot, "comment", who, article_id=a.id, name=_clean(b.name), email=_email(b.email), subject=a.title[:200] if a.title else "", body=body)
    db.commit()
    return {"ok": True, "comment": {"id": f.id, "name": f.name, "body": f.body, "created_at": f.created_at, "addressed": False, "replies": []}}


@public.post("/api/support/{key}/requests")
def new_request(key: str, b: RequestIn, request: Request, db: Session = Depends(get_db)):
    """The help form. The visitor gets a reference and a private link to follow it."""
    bot = _bot(db, key)
    who = visitor(request)
    if _bot_trap(b.website):
        return {"ok": True, "ref": "", "token": ""}
    _limit("request", who)
    aid = None
    if b.article_id is not None:
        try:
            aid = _shown(db, bot, b.article_id).id
        except HTTPException:
            aid = None
    f = _new(db, bot, "request", who, article_id=aid, name=_clean(b.name), email=_email(b.email), phone=_clean(b.phone)[:40],
             topic=_clean(b.topic)[:80], subject=_clean(b.subject)[:200], body=_clean(b.body))
    db.commit()
    return {"ok": True, "ref": f.ref, "token": f.token}


def _by_token(db: Session, bot: Chatbot, token: str) -> SpFeedback:
    f = db.scalar(select(SpFeedback).where(SpFeedback.token == token, SpFeedback.chatbot_id == bot.id, SpFeedback.kind == "request"))
    if not f:
        raise HTTPException(404, "We couldn't find that request. Check the link you were given.")
    return f


def _thread(db: Session, f: SpFeedback, everything: bool = False) -> list[dict]:
    q = select(SpReply).where(SpReply.feedback_id == f.id)
    if not everything:
        q = q.where(SpReply.public.is_(True))
    return [{"id": r.id, "author": r.author, "body": r.body, "public": r.public, "from_visitor": r.from_visitor, "created_at": r.created_at}
            for r in db.scalars(q.order_by(SpReply.id))]


@public.get("/api/support/{key}/requests/{token}")
def request_status(key: str, token: str, db: Session = Depends(get_db)):
    bot = _bot(db, key)
    f = _by_token(db, bot, token)
    a = db.get(SnArticle, f.article_id) if f.article_id else None
    return {"name": bot.name, "ref": f.ref, "status": f.status, "topic": f.topic, "subject": f.subject, "body": f.body, "from": f.name,
            "created_at": f.created_at, "addressed_at": f.addressed_at, "replies": _thread(db, f),
            "article": {"id": a.id, "title": a.title} if a and visible(a) else None}


class FollowIn(BaseModel):
    body: str = Field(min_length=1, max_length=6000)


@public.post("/api/support/{key}/requests/{token}/messages")
def follow_up(key: str, token: str, b: FollowIn, request: Request, db: Session = Depends(get_db)):
    """The visitor adds to their request. An addressed request opens again."""
    bot = _bot(db, key)
    f = _by_token(db, bot, token)
    _limit("followup", visitor(request))
    db.add(SpReply(feedback_id=f.id, author=f.name, body=_clean(b.body), public=True, from_visitor=True))
    f.status, f.seen, f.updated_at = "open", False, now()
    db.commit()
    return request_status(key, token, db)


# ── the SMEs' inbox, inside KB Curation ──

def _sme_bot(db: Session, key: str, user: User) -> tuple[Chatbot, set[int] | None]:
    bot = db.scalar(select(Chatbot).where(Chatbot.key == key))
    cats = allowed_cats(db, user, bot.id) if bot else set()
    if not bot or cats == set():
        raise HTTPException(404, "Knowledge base not found")
    return bot, cats


def _visible(db: Session, bot: Chatbot, cats: set[int] | None):
    """What this SME may see: everything for the whole KB; otherwise what is about articles in their categories."""
    q = select(SpFeedback).where(SpFeedback.chatbot_id == bot.id)
    if cats is not None:
        q = q.join(SnArticle, SnArticle.id == SpFeedback.article_id).where(SnArticle.category_id.in_(cats) | SnArticle.p_category_id.in_(cats))
    return q


def open_count(db: Session, bot: Chatbot, cats: set[int] | None) -> int:
    """For the menu badge: open comments, feedback and requests (hidden comments still count until addressed)."""
    q = _visible(db, bot, cats).where(SpFeedback.status == "open").subquery()
    return db.scalar(select(func.count()).select_from(q)) or 0


def _item(f: SpFeedback, titles: dict, replies: dict) -> dict:
    return {"id": f.id, "ref": f.ref, "kind": f.kind, "status": f.status, "hidden": f.hidden, "seen": f.seen, "name": f.name, "email": f.email,
            "phone": f.phone, "topic": f.topic, "subject": f.subject, "body": f.body, "created_at": f.created_at, "updated_at": f.updated_at,
            "addressed_by": f.addressed_by, "addressed_at": f.addressed_at, "article": titles.get(f.article_id) if f.article_id else None,
            "replies": replies.get(f.id, 0)}


@router.get("/api/chatbots/{key}/feedback")
def inbox(key: str, status: str = "open", kind: str = "", article_id: int | None = None, q: str = "", page: int = 1,
          user: User = Depends(current_user), db: Session = Depends(get_db)):
    bot, cats = _sme_bot(db, key, user)
    base = _visible(db, bot, cats)
    counted = base.subquery()
    by = {(k, s): n for k, s, n in db.execute(select(counted.c.kind, counted.c.status, func.count()).group_by(counted.c.kind, counted.c.status))}
    hidden = db.scalar(select(func.count()).select_from(base.where(SpFeedback.hidden.is_(True)).subquery())) or 0
    qq = base
    if status in ("open", "addressed"):
        qq = qq.where(SpFeedback.status == status)
    elif status == "hidden":
        qq = qq.where(SpFeedback.hidden.is_(True))
    if kind in KINDS:
        qq = qq.where(SpFeedback.kind == kind)
    if article_id is not None:
        qq = qq.where(SpFeedback.article_id == article_id)
    if q.strip():
        like = f"%{q.strip()}%"
        qq = qq.where(or_(SpFeedback.body.ilike(like), SpFeedback.subject.ilike(like), SpFeedback.name.ilike(like),
                          SpFeedback.email.ilike(like), SpFeedback.ref.ilike(like)))
    total = db.scalar(select(func.count()).select_from(qq.subquery())) or 0
    size, page = 30, max(1, page)
    rows = list(db.scalars(qq.order_by(SpFeedback.updated_at.desc(), SpFeedback.id.desc()).offset((page - 1) * size).limit(size)))
    titles = {a.id: {"id": a.id, "title": a.title, "number": a.number} for a in
              db.scalars(select(SnArticle).options(load_only(SnArticle.id, SnArticle.title, SnArticle.number))
                         .where(SnArticle.id.in_({f.article_id for f in rows if f.article_id})))}
    replies = dict(db.execute(select(SpReply.feedback_id, func.count()).where(SpReply.feedback_id.in_([f.id for f in rows])).group_by(SpReply.feedback_id)).all()) if rows else {}
    counts = {"open": sum(n for (k, s), n in by.items() if s == "open"), "addressed": sum(n for (k, s), n in by.items() if s == "addressed"),
              "hidden": hidden, "kinds": {k: sum(n for (kk, s), n in by.items() if kk == k and (status not in ("open", "addressed") or s == status)) for k in KINDS}}
    return {"items": [_item(f, titles, replies) for f in rows], "total": total, "page": page, "pages": max(1, -(-total // size)), "counts": counts,
            "support_on": bool(bot.support_on)}


def _mine(db: Session, key: str, fid: int, user: User) -> tuple[Chatbot, SpFeedback]:
    bot, cats = _sme_bot(db, key, user)
    f = db.scalar(_visible(db, bot, cats).where(SpFeedback.id == fid))
    if not f:
        raise HTTPException(404, "Not found")
    return bot, f


@router.get("/api/chatbots/{key}/feedback/{fid}")
def inbox_item(key: str, fid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    bot, f = _mine(db, key, fid, user)
    if not f.seen:
        f.seen = True
        db.commit()
    a = db.get(SnArticle, f.article_id) if f.article_id else None
    titles = {a.id: {"id": a.id, "title": a.title, "number": a.number, "shown": bool(bot.support_on) and visible(a)}} if a else {}
    d = _item(f, titles, {})
    d["thread"] = _thread(db, f, everything=True)
    return d


class ReplyIn(BaseModel):
    body: str = Field(min_length=1, max_length=6000)
    public: bool = True               # False: a note only SMEs see
    addressed: bool = False           # also mark it addressed


@router.post("/api/chatbots/{key}/feedback/{fid}/reply")
def reply(key: str, fid: int, b: ReplyIn, user: User = Depends(current_user), who: str = Depends(actor), db: Session = Depends(get_db)):
    bot, f = _mine(db, key, fid, user)
    public_reply = b.public and f.kind != "feedback"          # "not helpful" feedback has nowhere public to answer
    db.add(SpReply(feedback_id=f.id, author=who, body=_clean(b.body), public=public_reply))
    if b.addressed:
        f.status, f.addressed_by, f.addressed_at = "addressed", who, now()
    f.updated_at = now()
    db.commit()
    return inbox_item(key, fid, user, db)


class StatusIn(BaseModel):
    status: str = Field(pattern="^(open|addressed)$")


@router.post("/api/chatbots/{key}/feedback/{fid}/status")
def set_status(key: str, fid: int, b: StatusIn, user: User = Depends(current_user), who: str = Depends(actor), db: Session = Depends(get_db)):
    bot, f = _mine(db, key, fid, user)
    f.status = b.status
    f.addressed_by, f.addressed_at = (who, now()) if b.status == "addressed" else (None, None)
    f.updated_at = now()
    db.commit()
    return inbox_item(key, fid, user, db)


class HideIn(BaseModel):
    hidden: bool


@router.post("/api/chatbots/{key}/feedback/{fid}/hide")
def hide(key: str, fid: int, b: HideIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Take a public comment off the article (spam, personal details), or put it back."""
    bot, f = _mine(db, key, fid, user)
    if f.kind != "comment":
        raise HTTPException(400, "Only comments are shown publicly.")
    f.hidden = b.hidden
    f.updated_at = now()
    db.commit()
    return inbox_item(key, fid, user, db)


@router.get("/api/chatbots/{key}/feedback-summary/{aid}")
def article_summary(key: str, aid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """For the article page in KB Curation: what visitors think of it."""
    bot, cats = _sme_bot(db, key, user)
    a = db.get(SnArticle, aid)
    if not a or a.chatbot_id != bot.id or not fits(cats, a.category_id, a.p_category_id):
        raise HTTPException(404, "Article not found")
    rows = db.execute(select(SpFeedback.kind, SpFeedback.status, func.count()).where(SpFeedback.article_id == aid)
                      .group_by(SpFeedback.kind, SpFeedback.status)).all()
    s = db.get(SpStat, aid)
    return {"views": s.views if s else 0, "helpful": s.helpful if s else 0, "not_helpful": s.not_helpful if s else 0,
            "total": sum(n for _, _, n in rows), "open": sum(n for _, st, n in rows if st == "open"),
            "ticked": bool(a.support_shown), "site_on": bool(bot.support_on), "shown": bool(bot.support_on) and visible(a),
            "why_not": None if visible(a) or not a.support_shown else
            "it is Internal only" if INTERNAL in (a.labels or []) else "it isn't published" if a.status not in SHOWN else "it has no text"}


class SupportIn(BaseModel):
    on: bool


@router.put("/api/chatbots/{key}/support")
def set_support(key: str, b: SupportIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Turn this knowledge base's public support site on or off: admins and its KB owner."""
    bot = db.scalar(select(Chatbot).where(Chatbot.key == key))
    if not bot or (allowed_cats(db, user, bot.id) == set()):
        raise HTTPException(404, "Knowledge base not found")
    if not manages(user, bot.id):
        raise HTTPException(403, "Only admins and the owner of this knowledge base can do this.")
    bot.support_on = b.on
    db.commit()
    return {"support_on": bot.support_on}


# ── which articles the support site shows ──

class ShowIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=2000)
    shown: bool


@router.post("/api/chatbots/{key}/support/articles")
def show_articles(key: str, b: ShowIn, user: User = Depends(current_user), who: str = Depends(actor), db: Session = Depends(get_db)):
    """Tick or untick "Show on support site" for articles. Anyone who may change an article may do it; each change goes
    into the article's history."""
    from . import servicenow as sn
    bot, cats = _sme_bot(db, key, user)
    rows = list(db.scalars(select(SnArticle).where(SnArticle.chatbot_id == bot.id, SnArticle.id.in_(b.ids))))
    if len(rows) != len(set(b.ids)) or any(not fits(cats, a.category_id, a.p_category_id) for a in rows):
        raise HTTPException(404, "Article not found")
    if b.shown and any(INTERNAL in (a.labels or []) for a in rows):
        raise HTTPException(400, "Internal only articles can't be shown on the support site. Remove the flag first.")
    changed = 0
    for a in rows:
        if a.support_shown != b.shown:
            a.support_shown = b.shown
            sn.log(db, a, "support_shown" if b.shown else "support_hidden", who)
            changed += 1
    db.commit()
    return {"changed": changed}


@router.get("/api/chatbots/{key}/support/articles")
def site_articles(key: str, shown: str = "", q: str = "", category: int | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Published articles and whether the support site shows them, for choosing what goes on it."""
    bot, cats = _sme_bot(db, key, user)
    qq = select(SnArticle).options(load_only(SnArticle.id, SnArticle.number, SnArticle.title, SnArticle.labels, SnArticle.status, SnArticle.sn_state,
                                             SnArticle.category_id, SnArticle.p_category_id, SnArticle.support_shown, SnArticle.content)) \
        .where(SnArticle.chatbot_id == bot.id, SnArticle.status.in_(SHOWN))
    rows = [a for a in db.scalars(qq) if fits(cats, a.category_id, a.p_category_id)]
    allcats = _cats(db, bot)
    if category is not None and category in allcats:
        under = _under(allcats, category)
        rows = [a for a in rows if a.category_id in under]
    if q.strip():
        w = q.strip().lower()
        rows = [a for a in rows if w in (a.title or "").lower() or w in (a.number or "").lower()]
    total_shown = sum(1 for a in rows if visible(a))
    if shown == "yes":
        rows = [a for a in rows if a.support_shown]
    elif shown == "no":
        rows = [a for a in rows if not a.support_shown]
    st = _stats(db, (a.id for a in rows))
    rows.sort(key=lambda a: ((allcats[a.category_id].path if a.category_id in allcats else "~").lower(), (a.title or "").lower()))
    return {"support_on": bool(bot.support_on), "total": len(rows), "shown": total_shown,
            "categories": [{"id": c.id, "path": c.path} for c in sorted(allcats.values(), key=lambda c: c.path.lower())],
            "articles": [{"id": a.id, "number": a.number, "title": a.title, "status": a.status, "sn_state": a.sn_state,
                          "internal": INTERNAL in (a.labels or []), "ticked": bool(a.support_shown), "visible": visible(a),
                          "category": allcats[a.category_id].path if a.category_id in allcats else None,
                          "views": st[a.id].views if a.id in st else 0} for a in rows]}
