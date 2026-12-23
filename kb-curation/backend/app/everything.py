"""One search over the whole platform, and the same reach for the assistants.

Each part had its own search box: articles, Worklog, the support site, Personal KB. Here one question looks through
KB articles, Signal topics, visitor comments and requests, Worklog, the person's own Personal KB files and notes, their
Atlas (what was decided and is open in their Claude conversations), and the products that are apps of their own
(search_sources), always limited to what the person may open.
The Personal KB / Team KB assistant and Orbit's assistant (and so Claude over the connector) use the same functions,
so they can answer "what does the KB say about refunds" or "is anyone working on the SAT gap" as well."""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from . import search_sources, servicenow as sn, support
from . import work_core as core
from . import atlas_models  # noqa: F401  the Atlas tables, known wherever this search runs
from .db import get_db
from .models import Chatbot, PkChunk, PkProject, PkSource, SnArticle, SnCategory, SpFeedback, User
from .signal_models import SignalItem, SignalTopic
from .users import allowed_cats, article_in, can_work, current_user, fits

router = APIRouter(dependencies=[Depends(current_user)])
PER_KIND = 8
READ_CHARS = 12000


def _terms(q: str) -> list[str]:
    return [t for t in re.findall(r"\w+", (q or "").lower()) if len(t) > 1][:8]


def _all(terms: list[str], *cols):
    hay = func.lower(func.concat_ws(" ", *cols))
    return and_(*(hay.contains(t) for t in terms))


def _snippet(text: str | None, terms: list[str], width: int = 220) -> str:
    flat = " ".join(re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text or "").split())
    at = min((i for i in (flat.lower().find(t) for t in terms) if i >= 0), default=0)
    start = max(0, at - 60)
    return ("… " if start else "") + flat[start:start + width] + (" …" if start + width < len(flat) else "")


def _kbs(db: Session, user: User) -> list[tuple[Chatbot, set[int] | None]]:
    """The knowledge bases this person can open, each with what of it they may see (None: all)."""
    out = []
    for b in db.scalars(select(Chatbot).order_by(Chatbot.id)):
        cats = allowed_cats(db, user, b.id)
        if cats != set():
            out.append((b, cats))
    return out


def search(db: Session, user: User, q: str, limit: int = PER_KIND, kinds: set[str] | None = None) -> dict:
    """{articles, topics, visitors, work, personal, atlas, products}: each a list of {title, text, href, kb?, meta}.
    A hit in products has "external": its link leaves KB Curation for that product."""
    terms = _terms(q)
    out: dict[str, list[dict]] = {"articles": [], "topics": [], "visitors": [], "work": [], "personal": [], "atlas": [], "products": []}
    if not terms:
        return out
    want = lambda k: kinds is None or k in kinds  # noqa: E731
    kbs = _kbs(db, user)
    names = {b.id: b for b, _ in kbs}
    if want("articles"):
        for b, cats in kbs:
            title = func.coalesce(SnArticle.title, SnArticle.p_title)
            text = func.coalesce(SnArticle.content, SnArticle.p_content)
            rows = db.execute(select(SnArticle.id, SnArticle.number, title, text, SnArticle.status)
                              .where(SnArticle.chatbot_id == b.id, article_in(cats), SnArticle.status != "retired",
                                     _all(terms, title, SnArticle.number, text))
                              .order_by(_all(terms, title, SnArticle.number).desc(), SnArticle.status != "published", SnArticle.id).limit(limit)).all()
            out["articles"] += [{"id": aid, "title": f"{number + ' · ' if number else ''}{t or 'Untitled'}", "text": _snippet(body, terms),
                                 "href": f"/{b.key}/servicenow/article/{aid}", "kb": b.name, "meta": status.replace("_", " ")}
                                for aid, number, t, body, status in rows]
    whole = [b for b, cats in kbs if cats is None]
    if want("topics") and whole:
        hit = select(SignalItem.topic_id).where(_all(terms, SignalItem.question)).scalar_subquery()
        rows = db.scalars(select(SignalTopic).where(SignalTopic.chatbot_id.in_([b.id for b in whole]),
                                                    or_(_all(terms, SignalTopic.title, SignalTopic.summary), SignalTopic.id.in_(hit)))
                          .order_by(SignalTopic.updated_at.desc()).limit(limit)).all()
        for t in rows:
            n = db.scalar(select(func.count(SignalItem.id)).where(SignalItem.topic_id == t.id)) or 0
            out["topics"].append({"id": t.id, "title": t.title, "text": t.summary or "", "href": f"/{names[t.chatbot_id].key}/signal",
                                  "kb": names[t.chatbot_id].name, "meta": f"{n} question{'s' if n != 1 else ''} · {t.status}"})
    if want("visitors"):
        for b, cats in kbs:
            rows = db.scalars(support._visible(db, b, cats).where(_all(terms, SpFeedback.subject, SpFeedback.body, SpFeedback.ref, SpFeedback.name))
                              .order_by(SpFeedback.created_at.desc()).limit(limit)).all()
            out["visitors"] += [{"id": f.id, "title": f"{f.ref} · {f.subject or f.kind}", "text": _snippet(f.body, terms), "href": f"/{b.key}/feedback",
                                 "kb": b.name, "meta": f"{f.kind} · {f.status}"} for f in rows]
    if want("work") and can_work(user):
        keys = dict(db.execute(select(core.WorkProject.id, core.WorkProject.key)).all())
        for h in core.search(db, user, q, limit):
            key = keys.get(h.get("project_id"), "")
            if h["type"] == "issue":
                href = f"/work/i/{h['title'].split(' ')[0]}"
            elif h["type"] in ("project", "update"):
                href = f"/work/p/{key}"
            else:
                href = "/work"
            out["work"].append({"id": h["id"], "title": h["title"], "text": (h.get("text") or "")[:220], "href": href, "meta": h["type"]})
        out["work"] = out["work"][:limit]
    if (want("personal") or want("atlas")) and (user.is_admin or user.personal_kb):
        from . import atlas, personal as pk                    # they import this module's users of search
        if want("personal"):
            mine = pk.my_project_ids(db, user)
            named = _all(terms, PkSource.title, func.coalesce(PkSource.filename, ""))
            said = PkSource.id.in_(select(PkChunk.source_id).where(PkChunk.project_id.in_(mine), _all(terms, PkChunk.text)))
            for s, project in db.execute(select(PkSource, PkProject.name).join(PkProject, PkProject.id == PkSource.project_id)
                                         .where(PkSource.project_id.in_(mine), or_(named, said)).order_by(named.desc(), PkSource.updated_at.desc()).limit(limit)):
                body = db.scalar(select(PkChunk.text).where(PkChunk.source_id == s.id, _all(terms, PkChunk.text)).order_by(PkChunk.position).limit(1))
                out["personal"].append({"id": s.id, "title": s.title, "text": _snippet(body or s.text, terms), "href": f"/personal/{s.project_id}?source={s.id}",
                                        "kb": project, "meta": "note" if s.kind == "note" else "file"})
        if want("atlas"):
            for i, t in atlas.find_items(db, user, q, None, limit):
                out["atlas"].append({"id": i.id, "title": i.text, "text": f"From the conversation “{t.title}”" + (f": {i.quote}" if i.quote else ""),
                                     "href": f"/personal/atlas?item={i.id}", "meta": f"{i.kind}{' · ' + i.status if i.status else ''}"})
    if want("products"):
        out["products"] = search_sources.search(user, q, limit)
    return out


def as_text(found: dict) -> str:
    """Search results as lines an assistant can read."""
    labels = {"articles": "KB articles", "topics": "Signal topics (questions the assistants couldn't answer)",
              "visitors": "Visitor comments and requests", "work": "Worklog", "personal": "Their Personal KB files and notes",
              "atlas": "Their Atlas (decided and open in their Claude conversations)", "products": "Other TTU Online products"}
    parts = []
    for kind, rows in found.items():
        if rows:
            parts.append(f"{labels[kind]}:\n" + "\n".join(
                f"- {r['title']}{' (' + r['kb'] + ', ' + r['meta'] + ')' if r.get('kb') else ' (' + r['meta'] + ')'}"
                f"{' [article id ' + str(r['id']) + ']' if kind == 'articles' else ''}: {r['text']}" for r in rows))
    return "\n\n".join(parts) or "Nothing found."


def read_article(db: Session, user: User, ref) -> str:
    """One article's current text for an assistant, by id or KB number, if the person may open it."""
    ref = str(ref).strip()
    a = db.get(SnArticle, int(ref)) if ref.isdigit() else db.scalar(select(SnArticle).where(func.lower(SnArticle.number) == ref.lower())
                                                                       .order_by(SnArticle.status != "published").limit(1))
    if a is None or not fits(allowed_cats(db, user, a.chatbot_id), a.category_id, a.p_category_id) or allowed_cats(db, user, a.chatbot_id) == set():
        return f"There is no article {ref} that you can open."
    bot = db.get(Chatbot, a.chatbot_id)
    cat = db.get(SnCategory, a.category_id) if a.category_id else None
    title, text = (a.title, a.content) if a.content is not None else (a.p_title, a.p_content)
    state = a.status.replace("_", " ") + (" (the text below is the published one; a change is waiting for review)" if a.content is not None and sn.has_proposal(a) else
                                          " (not published yet: this is the draft)" if a.content is None else "")
    body = (text or "")[:READ_CHARS] + ("\n\n(The article is longer; this is the first part.)" if len(text or "") > READ_CHARS else "")
    return (f"{a.number or 'Article ' + str(a.id)} · {title or 'Untitled'}\nKnowledge base: {bot.name} · Category: {cat.path if cat else 'none'} · "
            f"State: {state} · Flags: {', '.join(a.labels or []) or 'none'}\n\n{body}")


@router.get("/api/search")
def search_all(q: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    found = search(db, user, q)
    return {"q": q, "total": sum(len(v) for v in found.values()), **found}
