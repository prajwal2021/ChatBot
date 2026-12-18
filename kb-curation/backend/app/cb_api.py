"""HTTP routes for the Chatbot section: the chatbot's own knowledge base, its links to KB Curation, review and publish."""
from __future__ import annotations

import re
import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer

from . import chatbot_kb as cb, docgen, servicenow as sn
from .cb_docx import DocError
from .config import CHATBOT_FEED_TOKEN, SUPPORT_SITE_URL
from .db import get_db
from .diffing import word_diff
from .models import Activity, CbCategory, CbEntry, CbEntryEvent, CbSource, CbVersion, Chatbot, SnArticle, SnCategory, SpFeedback, User
from .users import actor, allowed_cats, current_user, manages

router = APIRouter(dependencies=[Depends(current_user)])
feed = APIRouter()   # for the live chatbot, not for people: guarded by CHATBOT_FEED_TOKEN instead of a sign-in
MAX_DOC = 25 * 1024 * 1024


def get_bot(key: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> Chatbot:
    """The chatbot KB spans every category, so it is for people who have the whole knowledge base."""
    bot = db.scalar(select(Chatbot).where(Chatbot.key == key))
    cats = allowed_cats(db, user, bot.id) if bot else set()
    if not bot or cats == set():
        raise HTTPException(404, "Chatbot not found")
    if cats is not None:
        raise HTTPException(403, "The chatbot KB is for people with access to the whole knowledge base.")
    return bot


def admin_bot(bot: Chatbot = Depends(get_bot), user: User = Depends(current_user)) -> Chatbot:
    """The KB, for what only its runner may do: admins and its KB owner (users.manages)."""
    if not manages(user, bot.id):
        raise HTTPException(403, "Only admins and the owner of this knowledge base can do this.")
    return bot


def guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except (cb.CbError, DocError) as e:
        raise HTTPException(400, str(e))


def _cats(db: Session, bot: Chatbot) -> dict[int, CbCategory]:
    return {c.id: c for c in db.scalars(select(CbCategory).where(CbCategory.chatbot_id == bot.id))}


def _excerpt(text: str | None, n: int = 220) -> str:
    s = re.sub(r"\s+", " ", re.sub(r"^(?:#{2,3} |- |\d+\. )", "", text or "", flags=re.M)).strip()
    return s[:n] + ("…" if len(s) > n else "")


def _article(a: SnArticle | None, sn_cats: dict[int, SnCategory] | None = None) -> dict | None:
    if a is None:
        return None
    c = sn_cats.get(a.category_id) if sn_cats else None
    return {"id": a.id, "number": a.number, "title": a.title or a.p_title, "status": a.status, "internal": cb.is_internal(a),
            "category": c.path if c else None}


def entry_dict(e: CbEntry, cats: dict[int, CbCategory], arts: dict[int, SnArticle]) -> dict:
    c = cats.get(e.category_id)
    return {"id": e.id, "status": e.status, "title": e.title or e.p_title, "excerpt": _excerpt(e.content if e.content is not None else e.p_content),
            "category_id": e.category_id, "category": c.name if c else None, "kind": e.p_kind, "reason": e.p_reason, "edited": e.p_edited,
            "detected_at": e.detected_at, "match": e.match, "article": _article(arts.get(e.sn_article_id)), "revision": e.revision,
            "reviewer": e.reviewer, "reviewed_at": e.reviewed_at, "updated_at": e.updated_at}


def _articles_for(db: Session, entries: list[CbEntry]) -> dict[int, SnArticle]:
    ids = {e.sn_article_id for e in entries if e.sn_article_id}
    return {a.id: a for a in db.scalars(select(SnArticle).options(*sn.no_text()).where(SnArticle.id.in_(ids)))} if ids else {}


# ── overview and import ───────────────────────────────────────────────────────

@router.get("/api/chatbots/{key}/chatbot/overview")
def overview(bot: Chatbot = Depends(get_bot), user: User = Depends(current_user), db: Session = Depends(get_db)):
    st = dict(db.execute(select(CbEntry.status, func.count()).where(CbEntry.chatbot_id == bot.id).group_by(CbEntry.status)).all())
    linked = db.scalar(select(func.count()).select_from(CbEntry).where(CbEntry.chatbot_id == bot.id, CbEntry.status == "live",
                                                                       CbEntry.sn_article_id.is_not(None))) or 0
    imp = db.scalar(select(Activity).where(Activity.chatbot_id == bot.id, Activity.area == "chatbot", Activity.action == "import")
                    .order_by(Activity.id.desc()).limit(1))
    v = cb.latest(db, bot)
    d = cb.draft(db, bot)
    return {"entries": st.get("live", 0), "follows_article": linked, "waiting": cb.waiting(db, bot.id),
            "categories": db.scalar(select(func.count()).select_from(CbCategory).where(CbCategory.chatbot_id == bot.id)) or 0,
            "imported": {"at": imp.created_at, "by": imp.actor, **(imp.detail or {})} if imp else None,
            "published": {"number": v.number, "created_at": v.created_at, "created_by": v.created_by} if v else None,
            "unpublished": len(d["changes"]), "is_admin": manages(user, bot.id), "source": cb.source_state(db, bot)}


@router.post("/api/chatbots/{key}/chatbot/import")
async def import_doc(request: Request, replace: bool = False, bot: Chatbot = Depends(admin_bot), who: str = Depends(actor),
                     db: Session = Depends(get_db)):
    """Body: the chatbot's Word document (.docx bytes)."""
    data = await request.body()
    if not data or data[:2] != b"PK":
        raise HTTPException(400, "Send the chatbot's Word document (.docx).")
    if len(data) > MAX_DOC:
        raise HTTPException(413, "The document is too large.")
    return guard(cb.import_document, db, bot, data, who, replace)


@router.post("/api/chatbots/{key}/chatbot/check-document")
def check_document(bot: Chatbot = Depends(admin_bot), who: str = Depends(actor), db: Session = Depends(get_db)):
    """Look at the chatbot's Word document now; a changed document comes straight into the chatbot KB and is published."""
    return guard(cb.check_document, db, bot, f"Chatbot document (checked by {who})")


@router.get("/api/chatbots/{key}/chatbot/document")
def document(bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    """The whole chatbot KB on one page: every category with its entries in full."""
    cats = sorted(_cats(db, bot).values(), key=lambda c: (c.position, c.id))
    rows = db.scalars(select(CbEntry).options(defer(CbEntry.doc_content), defer(CbEntry.synced_content), defer(CbEntry.p_source_content))
                      .where(CbEntry.chatbot_id == bot.id, CbEntry.status == "live")).all()
    arts = _articles_for(db, rows)
    by: dict[int | None, list[CbEntry]] = {}
    for e in sorted(rows, key=lambda e: (e.position, e.id)):
        by.setdefault(e.category_id, []).append(e)
    item = lambda e: {"id": e.id, "title": e.title, "content": e.content or "", "kind": e.p_kind, "revision": e.revision,
                      "article": _article(arts.get(e.sn_article_id)), "updated_at": e.updated_at}
    out = [{"id": c.id, "name": c.name, "links": len(c.sn_category_ids or []), "entries": [item(e) for e in by.get(c.id, [])]} for c in cats if by.get(c.id)]
    if by.get(None):
        out.append({"id": None, "name": cb.UNFILED, "links": 0, "entries": [item(e) for e in by[None]]})
    return {"categories": out, "entries": len(rows)}


@router.post("/api/chatbots/{key}/chatbot/sync")
def sync(bot: Chatbot = Depends(get_bot), who: str = Depends(actor), db: Session = Depends(get_db)):
    return cb.sync_all(db, bot, who)


# ── categories and their links to KB Curation ─────────────────────────────────

def category_rows(db: Session, bot: Chatbot) -> list[dict]:
    sn_cats = {c.id: c for c in db.scalars(select(SnCategory).where(SnCategory.chatbot_id == bot.id))}
    counts = dict(db.execute(select(CbEntry.category_id, func.count()).where(CbEntry.chatbot_id == bot.id, CbEntry.status == "live")
                             .group_by(CbEntry.category_id)).all())
    waits = dict(db.execute(select(CbEntry.category_id, func.count()).where(CbEntry.chatbot_id == bot.id, cb.todo_clause())
                            .group_by(CbEntry.category_id)).all())
    kids: dict[int | None, list[int]] = {}
    for c in sn_cats.values():
        kids.setdefault(c.parent_id, []).append(c.id)

    def under(ids: list[int]) -> set[int]:
        out, todo = set(), list(ids)
        while todo:
            c = todo.pop()
            if c not in out:
                out.add(c)
                todo.extend(kids.get(c, []))
        return out

    in_kb = set(db.scalars(select(CbEntry.sn_article_id).where(CbEntry.chatbot_id == bot.id, CbEntry.sn_article_id.is_not(None),
                                                               CbEntry.status.in_(("live", "proposed")))))
    live = db.execute(select(SnArticle.id, SnArticle.category_id, SnArticle.labels).where(
        SnArticle.chatbot_id == bot.id, SnArticle.status.in_(cb.LIVE_ARTICLE), SnArticle.content.is_not(None))).all()
    rows = []
    for c in sorted(_cats(db, bot).values(), key=lambda c: (c.position, c.id)):
        scope = under(c.sn_category_ids or [])
        rows.append({"id": c.id, "name": c.name, "origin": c.origin, "linked_by": c.linked_by, "entries": counts.get(c.id, 0),
                     "waiting": waits.get(c.id, 0),
                     "links": [{"id": i, "path": sn_cats[i].path} for i in c.sn_category_ids or [] if i in sn_cats],
                     "not_in_chatbot": sum(1 for aid, cid, labels in live if cid in scope and aid not in in_kb and cb.INTERNAL not in (labels or []))})
    return rows


@router.get("/api/chatbots/{key}/chatbot/categories")
def categories(bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    sn_cats = sorted(db.scalars(select(SnCategory).where(SnCategory.chatbot_id == bot.id, SnCategory.active.is_(True))), key=lambda c: c.path.lower())
    return {"categories": category_rows(db, bot), "curation_categories": [{"id": c.id, "path": c.path} for c in sn_cats]}


class CategoryIn(BaseModel):
    name: str | None = None
    sn_category_ids: list[int] | None = None


@router.patch("/api/chatbots/{key}/chatbot/categories/{cid}")
def update_category(cid: int, b: CategoryIn, bot: Chatbot = Depends(get_bot), who: str = Depends(actor), db: Session = Depends(get_db)):
    c = db.get(CbCategory, cid)
    if not c or c.chatbot_id != bot.id:
        raise HTTPException(404, "Category not found")
    if b.name is not None:
        if not b.name.strip():
            raise HTTPException(400, "The category needs a name.")
        c.name = b.name.strip()[:120]
    if b.sn_category_ids is not None:
        ok = set(db.scalars(select(SnCategory.id).where(SnCategory.chatbot_id == bot.id, SnCategory.id.in_(b.sn_category_ids))))
        c.sn_category_ids, c.linked_by = [i for i in dict.fromkeys(b.sn_category_ids) if i in ok], who
        cb.record(db, bot.id, "links", who, f"Changed the KB Curation categories that “{c.name}” follows", category_id=c.id, links=c.sn_category_ids)
    db.commit()
    return next(r for r in category_rows(db, bot) if r["id"] == cid)


@router.get("/api/chatbots/{key}/chatbot/categories/{cid}/missing")
def missing(cid: int, bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    """Published KB Curation articles in the categories this one follows that are not in the chatbot KB."""
    c = db.get(CbCategory, cid)
    if not c or c.chatbot_id != bot.id:
        raise HTTPException(404, "Category not found")
    sn_cats = {x.id: x for x in db.scalars(select(SnCategory).where(SnCategory.chatbot_id == bot.id))}
    kids: dict[int | None, list[int]] = {}
    for x in sn_cats.values():
        kids.setdefault(x.parent_id, []).append(x.id)
    scope, todo = set(), list(c.sn_category_ids or [])
    while todo:
        x = todo.pop()
        if x not in scope:
            scope.add(x)
            todo.extend(kids.get(x, []))
    in_kb = set(db.scalars(select(CbEntry.sn_article_id).where(CbEntry.chatbot_id == bot.id, CbEntry.sn_article_id.is_not(None),
                                                               CbEntry.status.in_(("live", "proposed")))))
    arts = db.scalars(select(SnArticle).where(SnArticle.chatbot_id == bot.id, SnArticle.status.in_(cb.LIVE_ARTICLE), SnArticle.content.is_not(None),
                                              SnArticle.category_id.in_(scope)).order_by(SnArticle.title)).all() if scope else []
    return [_article(a, sn_cats) for a in arts if a.id not in in_kb and not cb.is_internal(a)]


class SuggestIn(BaseModel):
    article_id: int


@router.post("/api/chatbots/{key}/chatbot/suggest")
def suggest(b: SuggestIn, bot: Chatbot = Depends(get_bot), who: str = Depends(actor), db: Session = Depends(get_db)):
    a = db.get(SnArticle, b.article_id)
    if not a or a.chatbot_id != bot.id:
        raise HTTPException(404, "Article not found")
    return {"id": guard(cb.suggest_article, db, bot, a, who).id}


# ── entries ───────────────────────────────────────────────────────────────────

@router.get("/api/chatbots/{key}/chatbot/entries")
def entries(view: str = "kb", category_id: int | None = None, q: str = "", bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    """view=kb: what the chatbot KB holds. view=review: changes waiting for a reviewer."""
    # a list shows a short excerpt: the document's and the article's copies of the text stay in the database
    stmt = select(CbEntry).options(defer(CbEntry.doc_content), defer(CbEntry.synced_content), defer(CbEntry.p_source_content)).where(CbEntry.chatbot_id == bot.id)
    stmt = stmt.where(cb.todo_clause()) if view == "review" else stmt.where(CbEntry.status == "live")
    if category_id is not None:
        stmt = stmt.where(CbEntry.category_id == category_id)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(CbEntry.title.ilike(like) | CbEntry.content.ilike(like) | CbEntry.p_title.ilike(like) | CbEntry.p_content.ilike(like))
    rows = db.scalars(stmt).all()
    cats = _cats(db, bot)
    arts = _articles_for(db, rows)
    if view == "review":
        rows.sort(key=lambda e: (e.detected_at or e.created_at), reverse=True)
    else:
        rows.sort(key=lambda e: (cats[e.category_id].position if e.category_id in cats else 10**6, e.position, e.id))
    return [entry_dict(e, cats, arts) for e in rows]


def _entry(db: Session, bot: Chatbot, eid: int) -> CbEntry:
    e = db.get(CbEntry, eid)
    if not e or e.chatbot_id != bot.id:
        raise HTTPException(404, "Entry not found")
    return e


@router.get("/api/chatbots/{key}/chatbot/entries/{eid}")
def entry(eid: int, bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    e = _entry(db, bot, eid)
    cats = _cats(db, bot)
    a = db.get(SnArticle, e.sn_article_id) if e.sn_article_id else None
    sn_cats = {c.id: c for c in db.scalars(select(SnCategory).where(SnCategory.chatbot_id == bot.id))} if a else {}
    d = entry_dict(e, cats, {a.id: a} if a else {})
    d["article"] = _article(a, sn_cats)
    old = f"{e.title or ''}\n{e.content or ''}" if e.content is not None else ""
    new = f"{e.p_title or e.title or ''}\n{e.p_content or ''}" if e.p_kind in ("update", "new") else ""
    waiting_ids = [i for i, _ in sorted(db.execute(select(CbEntry.id, func.coalesce(CbEntry.detected_at, CbEntry.created_at))
                                                   .where(CbEntry.chatbot_id == bot.id, cb.todo_clause())).all(), key=lambda x: x[1], reverse=True)]
    d.update({
        "content": e.content, "proposed": {"title": e.p_title, "content": e.p_content} if e.p_kind in ("update", "new") else None,
        "word_diff": word_diff(old, new) if e.p_kind == "update" else None,
        # what changed in the article itself since this entry last caught up with it
        "article_diff": word_diff(f"{e.synced_title or ''}\n{e.synced_content}", f"{e.p_source_title or ''}\n{e.p_source_content}")
        if e.p_kind == "update" and e.synced_content is not None and e.p_source_content is not None else None,
        "in_step": bool(a) and e.synced_content is not None and (e.synced_title, e.synced_content) == cb.article_text(a),
        "next_id": next((i for i in waiting_ids if i != e.id), None),
        "history": [{"id": h.id, "action": h.action, "actor": h.actor, "detail": {k: v for k, v in (h.detail or {}).items() if k in ("note", "match", "kept_wording")},
                     "created_at": h.created_at}
                    for h in db.scalars(select(CbEntryEvent).where(CbEntryEvent.entry_id == e.id).order_by(CbEntryEvent.id.desc()).limit(50))],
    })
    return d


class EditIn(BaseModel):
    title: str | None = None
    content: str | None = None
    category_id: int | None = None
    article_id: int | None = None      # 0 = stop following an article


@router.patch("/api/chatbots/{key}/chatbot/entries/{eid}")
def edit(eid: int, b: EditIn, bot: Chatbot = Depends(get_bot), who: str = Depends(actor), db: Session = Depends(get_db)):
    e = _entry(db, bot, eid)
    if b.category_id is not None:
        c = db.get(CbCategory, b.category_id)
        if not c or c.chatbot_id != bot.id:
            raise HTTPException(400, "Choose one of this chatbot's categories.")
        e.category_id = c.id
        cb.log(db, e, "moved", who, category=c.name)
    if b.article_id is not None:
        if b.article_id == 0:
            e.sn_article_id, e.match, e.synced_title, e.synced_content = None, None, None, None
        else:
            a = db.get(SnArticle, b.article_id)
            if not a or a.chatbot_id != bot.id or a.status not in cb.LIVE_ARTICLE:
                raise HTTPException(400, "Choose a published article of this knowledge base.")
            e.sn_article_id, e.match = a.id, "person"
            e.synced_title, e.synced_content = cb.article_text(a)   # in step from now on
        cb.log(db, e, "relinked", who, article_id=b.article_id or None)
    db.commit()
    if b.content is not None:
        guard(cb.edit_proposal, db, e, b.title or "", b.content, who)
    return entry(eid, bot, db)


class TextIn(BaseModel):
    title: str = ""
    content: str


@router.put("/api/chatbots/{key}/chatbot/entries/{eid}/text")
def edit_text(eid: int, b: TextIn, bot: Chatbot = Depends(get_bot), who: str = Depends(actor), db: Session = Depends(get_db)):
    """Change an entry's own text directly. It waits in "not published yet" until the next version."""
    e = _entry(db, bot, eid)
    guard(cb.edit_entry, db, e, b.title, b.content, who)
    return {"id": e.id, "title": e.title, "content": e.content, "revision": e.revision, "kind": e.p_kind}


class ActIn(BaseModel):
    note: str = ""


@router.post("/api/chatbots/{key}/chatbot/entries/{eid}/{action}")
def act(eid: int, action: str, b: ActIn, bot: Chatbot = Depends(get_bot), who: str = Depends(actor), db: Session = Depends(get_db)):
    if action not in ("approve", "reject"):
        raise HTTPException(404, "Unknown action")
    e = _entry(db, bot, eid)
    guard(cb.approve if action == "approve" else cb.reject, db, e, who, b.note)
    return {"ok": True, "status": e.status}


@router.get("/api/chatbots/{key}/chatbot/articles")
def article_search(q: str = "", bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    """Published KB Curation articles, to pick the one an entry should follow."""
    stmt = select(SnArticle).where(SnArticle.chatbot_id == bot.id, SnArticle.status.in_(cb.LIVE_ARTICLE), SnArticle.content.is_not(None))
    if q.strip():
        stmt = stmt.where(SnArticle.title.ilike(f"%{q.strip()}%") | SnArticle.number.ilike(f"%{q.strip()}%"))
    sn_cats = {c.id: c for c in db.scalars(select(SnCategory).where(SnCategory.chatbot_id == bot.id))}
    return [_article(a, sn_cats) for a in db.scalars(stmt.order_by(SnArticle.title).limit(30))]


# ── publish: a snapshot kept in the app (the live chatbot is not touched) ─────

def version_dict(v: CbVersion, full: bool = False) -> dict:
    d = {"id": v.id, "number": v.number, "note": v.note, "created_by": v.created_by, "created_at": v.created_at, "stats": v.stats or {}}
    if full:
        d["items"], d["changes"] = v.items, v.changes
    return d


@router.get("/api/chatbots/{key}/chatbot/draft")
def draft(bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    return cb.draft(db, bot)


class PublishIn(BaseModel):
    note: str = ""
    override: str = ""      # an admin's reason to publish although the release check didn't pass


@router.post("/api/chatbots/{key}/chatbot/publish")
def do_publish(b: PublishIn, bot: Chatbot = Depends(admin_bot), user: User = Depends(current_user), who: str = Depends(actor),
               db: Session = Depends(get_db)):
    from . import gate
    reason = gate.check_publish(db, bot, user, b.override)      # 409 while the release check blocks it
    v = guard(cb.publish_version, db, bot, b.note, who)
    if reason:
        cb.record(db, bot.id, "published_unchecked", who, f"Published chatbot KB version {v.number} without passing the release check: {reason}",
                  version=v.number, reason=reason)
        db.commit()
    return version_dict(v)


@router.get("/api/chatbots/{key}/chatbot/versions")
def versions(bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    return [version_dict(v) for v in db.scalars(select(CbVersion).where(CbVersion.chatbot_id == bot.id).order_by(CbVersion.number.desc()))]


def _version(db: Session, bot: Chatbot, number: int | None) -> CbVersion:
    v = cb.latest(db, bot) if not number else db.scalar(select(CbVersion).where(CbVersion.chatbot_id == bot.id, CbVersion.number == number))
    if not v:
        raise HTTPException(404, "No published version yet" if not number else "Version not found")
    return v


@router.get("/api/chatbots/{key}/chatbot/versions/{number}")
def version(number: int, bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    return version_dict(_version(db, bot, number), full=True)


@router.get("/api/chatbots/{key}/chatbot/export")
def export(format: str = "json", version: int | None = None, bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    v = _version(db, bot, version)
    name = f"{bot.key}-chatbot-kb-v{v.number}"
    when = v.created_at
    if format == "md":
        return Response(docgen.build_markdown(f"{bot.name} Chatbot", v.number, when.strftime("%B %d, %Y"), v.items),
                        media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}.md"'})
    if format == "docx":
        return Response(docgen.build_docx(f"{bot.name} Chatbot", v.number, when.strftime("%B %d, %Y"), v.items),
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f'attachment; filename="{name}.docx"'})
    if format == "chatbot":                                # exactly the file the live chatbot is given
        return Response(cb.chatbot_document(v), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f'attachment; filename="{name}-as-the-chatbot-reads-it.docx"'})
    if format == "json":
        return docgen.build_json(f"{bot.key}-chatbot", f"{bot.name} Chatbot", v.number, when.isoformat(), v.items)
    raise HTTPException(400, "format must be json, md, docx or chatbot")


class FeedIn(BaseModel):
    on: bool


@router.get("/api/chatbots/{key}/chatbot/feed")
def feed_state(bot: Chatbot = Depends(get_bot), user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The switch as the Release page shows it for a chatbot that reads the knowledge base itself."""
    return {**cb.source_state(db, bot), "is_admin": manages(user, bot.id)}


@router.get("/api/chatbots/{key}/chatbot/direct")
def direct_kb(category: str = "", q: str = "", audience: str = "external", bot: Chatbot = Depends(get_bot), user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The Chatbot KB page of a chatbot that reads the knowledge base itself: exactly what the live chatbot was given."""
    if not bot.direct_feed:
        raise HTTPException(404, "This chatbot has a chatbot knowledge base of its own.")
    v = sn.latest(db, bot)
    return {**cb.direct_kb(v, category, q, audience), "state": {**cb.source_state(db, bot), "is_admin": manages(user, bot.id)},
            "release": {"number": v.number, "at": v.created_at.isoformat(), "by": v.created_by} if v else None}


@router.get("/api/chatbots/{key}/chatbot/direct/document")
def direct_file(bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    """The Word document the live chatbot reads, to download and check."""
    v = sn.latest(db, bot) if bot.direct_feed else None
    if v is None:
        raise HTTPException(404, "Nothing has been released yet.")
    return Response(cb.direct_document(v), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'attachment; filename="{bot.key}-kb-v{v.number}-as-the-chatbot-reads-it.docx"'})


@router.put("/api/chatbots/{key}/chatbot/feed")
def switch_feed(b: FeedIn, bot: Chatbot = Depends(admin_bot), who: str = Depends(actor), db: Session = Depends(get_db)):
    return guard(cb.set_feed, db, bot, b.on, who)


# ── the feed the live chatbot reads ───────────────────────────────────────────

def feed_auth(x_feed_token: str | None = Header(default=None)) -> None:
    if not CHATBOT_FEED_TOKEN:
        raise HTTPException(403, "The feed is turned off on this server.")
    if not x_feed_token or not secrets.compare_digest(x_feed_token, CHATBOT_FEED_TOKEN):
        raise HTTPException(403, "Wrong feed token.")


def _feed_state(db: Session, key: str):
    """(chatbot, the version the chatbot should read, its switch row). For a direct chatbot the version is the latest
    release; otherwise the latest published chatbot KB version."""
    bot = db.scalar(select(Chatbot).where(Chatbot.key == key))
    if not bot:
        raise HTTPException(404, "Chatbot not found")
    return bot, (sn.latest(db, bot) if bot.direct_feed else cb.latest(db, bot)), db.get(CbSource, bot.id)


@feed.get("/api/chatbot-feed/{key}", dependencies=[Depends(feed_auth)])
def feed_status(key: str, db: Session = Depends(get_db)):
    """What the chatbot asks before each check: is the switch on, and which version is current."""
    bot, v, src = _feed_state(db, key)
    on = bool(src and src.feed_on and v)
    entries = len(cb.direct_items(v)) if bot.direct_feed else len(v.items) if v else 0
    return {"enabled": on, "version": v.number if v else None, "published_at": v.created_at if v else None,
            "entries": entries, "filename": (src.filename if src else None) or (f"{bot.key}-kb.docx" if bot.direct_feed else "document.docx")}


@feed.get("/api/chatbot-feed/{key}/document", dependencies=[Depends(feed_auth)])
def feed_document(key: str, db: Session = Depends(get_db)):
    bot, v, src = _feed_state(db, key)
    if not (src and src.feed_on and v):
        raise HTTPException(409, "The switch is off for this chatbot.")
    return Response(cb.direct_document(v) if bot.direct_feed else cb.chatbot_document(v), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"X-KB-Version": str(v.number)})


@feed.get("/api/chatbot-feed/{key}/sections", dependencies=[Depends(feed_auth)])
def feed_sections(key: str, db: Session = Depends(get_db)):
    """Which article each block of the fed document came from, so the chatbot's logs and traces can name the article
    behind an answer. One row per block, keyed by the block's opening line as it stands in the document."""
    bot, v, src = _feed_state(db, key)
    if not (src and src.feed_on and v):
        raise HTTPException(409, "The switch is off for this chatbot.")
    return {"version": v.number, "sections": cb.feed_sections(db, bot, v)}


class HandoffTurn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=8000)


class HandoffIn(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    name: str = Field(default="", max_length=80)
    email: str = Field(default="", max_length=160)
    note: str = Field(default="", max_length=2000)
    conversation: list[HandoffTurn] = Field(default_factory=list, max_length=40)
    log_id: str = Field(default="", max_length=64)
    article_id: int | None = None
    visitor: str = Field(default="", max_length=64)


# Numbers that identify a person: a TTU R-number, a Social Security number, a 9-digit id. Visitors are asked not to
# send them; the ones they send anyway are masked before anything is stored.
_IDS = re.compile(r"\b[Rr]\d{8}\b|\b\d{3}-\d{2}-\d{4}\b|\b\d{9}\b")


def mask_ids(text: str) -> str:
    return _IDS.sub("[number removed]", text or "")


@feed.post("/api/chatbot-feed/{key}/handoff", dependencies=[Depends(feed_auth)])
def feed_handoff(key: str, b: HandoffIn, db: Session = Depends(get_db)):
    """A chatbot visitor asks for a person: the question and the conversation land in the SMEs' inbox as a request,
    next to the ones from the support site. The visitor gets a reference, and a private link to follow it when the
    support site is on."""
    from . import support
    bot = db.scalar(select(Chatbot).where(Chatbot.key == key))
    if not bot:
        raise HTTPException(404, "Chatbot not found")
    email = support._email(b.email) if b.email.strip() else ""
    log_id = b.log_id.strip()[:64]
    if log_id:                                              # one case per answer: a second click gets the same one
        same = db.scalar(select(SpFeedback).where(SpFeedback.chatbot_id == bot.id, SpFeedback.log_id == log_id).limit(1))
        if same:
            url = f"{SUPPORT_SITE_URL}/support/{bot.key}/request/{same.token}" if SUPPORT_SITE_URL and bot.support_on else None
            return {"ref": same.ref, "url": url}
    a = db.get(SnArticle, b.article_id) if b.article_id else None
    clean = lambda t: mask_ids(support._clean(t))   # noqa: E731
    lines = [clean(b.question)]
    if b.note.strip():
        lines += ["", "What they added:", clean(b.note)]
    if b.conversation:
        lines += ["", "The conversation with the chatbot:"]
        lines += [f"{'Visitor' if t.role == 'user' else 'Chatbot'}: {clean(t.content)[:1500]}" for t in b.conversation[-12:]]
    f = support._new(db, bot, "request", b.visitor or "chatbot", article_id=a.id if a and a.chatbot_id == bot.id else None,
                     name=support._clean(b.name)[:80] or "Chatbot visitor", email=email, topic="From the chatbot",
                     subject=clean(b.question)[:200], body="\n".join(lines)[:6000], log_id=log_id)
    db.commit()
    url = f"{SUPPORT_SITE_URL}/support/{bot.key}/request/{f.token}" if SUPPORT_SITE_URL and bot.support_on else None
    return {"ref": f.ref, "url": url}
