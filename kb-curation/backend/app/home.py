"""Numbers for the Home page: one screen that says what needs a person, where the knowledge base stands, and how it
flows from ServiceNow to the live chatbot. Read-only; built on the Insights numbers plus the Chatbot section's."""
from __future__ import annotations

from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import chatbot_kb, insights, servicenow as sn
from .models import Activity, CbEntry, Chatbot, SnArticle, SnCategory, User, now
from .users import allowed_cats, article_in, manages, sees_releases
from .web_agent import chat_link


def home(db: Session, bot: Chatbot, cats: set[int] | None, user: User, weeks: int = 8) -> dict:
    d = insights.insights(db, bot, cats, weeks=weeks, releases=sees_releases(user, bot.id))
    full = cats is None                                   # the Chatbot section and bot-wide history are for people with the whole KB

    # published articles by top-level category
    cmap = {c.id: c for c in db.scalars(select(SnCategory).where(SnCategory.chatbot_id == bot.id))}
    tops: Counter = Counter()
    for cid in db.scalars(select(SnArticle.category_id).where(SnArticle.chatbot_id == bot.id, article_in(cats),
                                                               SnArticle.status.in_(insights.LIVE))):
        tops[cmap[cid].path.split(" > ")[0] if cid in cmap else "No category"] += 1

    last_import = db.scalar(select(func.max(Activity.created_at)).where(Activity.chatbot_id == bot.id, Activity.action == "import"))
    chatbot = None
    recent = []
    if full and bot.direct_feed:                          # the release is the chatbot KB: nothing to review or publish apart
        v = sn.latest(db, bot)
        n = len(chatbot_kb.direct_items(v))
        chatbot = {"direct": True, "entries": n, "waiting": 0, "unpublished": 0,
                   "version": {"number": v.number, "at": v.created_at, "entries": n} if v else None,
                   "source": chatbot_kb.source_state(db, bot)}
    elif full:
        v = chatbot_kb.latest(db, bot)
        src = chatbot_kb.source_state(db, bot)
        chatbot = {
            "direct": False,
            "entries": db.scalar(select(func.count()).select_from(CbEntry).where(CbEntry.chatbot_id == bot.id, CbEntry.status == "live")) or 0,
            "waiting": chatbot_kb.waiting(db, bot.id), "unpublished": chatbot_kb.unpublished(db, bot),
            "version": {"number": v.number, "at": v.created_at, "entries": len(v.items)} if v else None,
            "source": src,
        }
    if full:
        recent = [{"id": a.id, "summary": a.summary, "actor": a.actor, "at": a.created_at, "area": a.area}
                  for a in db.scalars(select(Activity).where(Activity.chatbot_id == bot.id).order_by(Activity.id.desc()).limit(8))]
    return {
        "generated_at": now(), "name": bot.name, "user": user.name, "is_admin": manages(user, bot.id), "weeks": d["weeks"],
        "articles": d["articles"], "total": d["total"], "live": d["live"],
        "todo": {"total": d["todo"]["total"], "kinds": d["todo"]["kinds"], "oldest": d["todo"]["oldest"][:1]},
        "decisions": {"total": d["decisions"]["total"], "by_week": d["decisions"]["by_week"]},
        "pages": {k: d["pages"][k] for k in ("total", "ok", "error", "pending", "last_checked")} | {"next_check": sn.next_slot(now()) if d["pages"]["total"] else None},
        "coverage": {"live": d["coverage"]["live"], "covered": d["coverage"]["covered"]},
        "releases": d["releases"] and {"latest": d["releases"]["latest"], "unreleased": d["releases"]["unreleased"]},
        "categories": [{"name": n, "articles": c} for n, c in tops.most_common(8)],
        "last_import": last_import, "chatbot": chatbot, "recent": recent, "chat_url": chat_link(db, bot),
    }


def overview(db: Session, user: User) -> dict:
    """One screen for every knowledge base this person can open: the same headline numbers as each Home page, side by
    side, with the totals on top."""
    kbs = []
    for bot in db.scalars(select(Chatbot).order_by(Chatbot.id)):
        cats = allowed_cats(db, user, bot.id)
        if cats == set():
            continue
        h = home(db, bot, cats, user)
        cb = h["chatbot"]
        kbs.append({
            "key": bot.key, "name": bot.name, "description": bot.description, "whole": cats is None,
            "live": h["live"], "total": h["total"], "articles": h["articles"], "todo": h["todo"]["total"],
            "pages": h["pages"], "releases": h["releases"], "last_import": h["last_import"],
            "decisions": h["decisions"]["total"], "weeks": h["weeks"],
            "chatbot": cb and {"direct": cb["direct"], "entries": cb["entries"], "waiting": cb["waiting"], "unpublished": cb["unpublished"],
                               "version": cb["version"], "feed_on": bool(cb["source"].get("feed_on"))},
            "recent": h["recent"][:1], "chat_url": h["chat_url"], "manage": manages(user, bot.id),
        })
    return {
        "generated_at": now(), "user": user.name, "is_admin": bool(user.is_admin), "kbs": kbs,
        "totals": {"kbs": len(kbs), "live": sum(k["live"] for k in kbs), "todo": sum(k["todo"] for k in kbs),
                   "pages": sum(k["pages"]["total"] for k in kbs), "page_errors": sum(k["pages"]["error"] for k in kbs),
                   "chatbot_waiting": sum((k["chatbot"] or {}).get("waiting", 0) for k in kbs),
                   "unreleased": sum((k["releases"] or {}).get("unreleased", 0) for k in kbs),
                   "chatbots_on": sum(1 for k in kbs if k["chatbot"] and k["chatbot"]["feed_on"])},
    }
