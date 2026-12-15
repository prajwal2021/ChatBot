"""Article health: one score per live article from everything the platform already knows about it.

The pieces were each kept in their own corner: the support site's views and Helpful votes, what visitors wrote, what
the live chatbot said when someone tried the article, the Signal topics tied to it, its age, ServiceNow's valid-to
date. Here they become a score (100 = nothing wrong known) with the reasons in plain words, so a reviewer sees which
articles to look at first. An article can also have an owner and a date it should be reviewed by."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import servicenow as sn
from .insights import LIVE, STALE_DAYS, _sn_time
from .models import Chatbot, SnArticle, SpFeedback, SpStat, TryLog, User, now
from .signal_models import SignalItem, SignalTopic
from .users import allowed_cats, article_in

TRY_DAYS = 90
MIN_VOTES = 3


def level(score: int) -> str:
    return "good" if score >= 80 else "watch" if score >= 50 else "attention"


def _valid_to(s: str | None) -> date | None:
    try:
        return datetime.strptime((s or "")[:10], "%Y-%m-%d").date() if s else None
    except ValueError:
        return None


def facts(db: Session, bot: Chatbot, ids: set[int]) -> dict[int, dict]:
    """What is known about each article, from the other parts of the app."""
    out: dict[int, dict] = defaultdict(lambda: {"views": 0, "helpful": 0, "not_helpful": 0, "open_feedback": 0, "tries": {},
                                                "last_try": None, "topics": 0, "questions": 0})
    if not ids:
        return out
    for s in db.scalars(select(SpStat).where(SpStat.article_id.in_(ids))):
        out[s.article_id].update(views=s.views, helpful=s.helpful, not_helpful=s.not_helpful)
    for aid, n in db.execute(select(SpFeedback.article_id, func.count()).where(SpFeedback.article_id.in_(ids), SpFeedback.status == "open")
                             .group_by(SpFeedback.article_id)):
        out[aid]["open_feedback"] = n
    since = now() - timedelta(days=TRY_DAYS)
    for aid, verdict, at in db.execute(select(TryLog.article_id, TryLog.verdict, TryLog.created_at)
                                       .where(TryLog.article_id.in_(ids), TryLog.verdict.is_not(None), TryLog.created_at >= since)
                                       .order_by(TryLog.created_at)):
        f = out[aid]
        f["tries"][verdict] = f["tries"].get(verdict, 0) + 1
        f["last_try"] = verdict                                  # rows come oldest first, so this ends on the latest
    from .signal_loop import verified
    for t in db.scalars(select(SignalTopic).where(SignalTopic.article_id.in_(ids), SignalTopic.status != "dismissed")):
        if verified(t.recheck):
            continue
        out[t.article_id]["topics"] += 1
        out[t.article_id]["questions"] += db.scalar(select(func.count(SignalItem.id)).where(SignalItem.topic_id == t.id)) or 0
    return out


def score(a: SnArticle, f: dict, today: date | None = None) -> dict:
    """{score, level, reasons} for one live article."""
    today = today or now().date()
    t = now()
    points, reasons = 100, []

    def take(n: int, why: str) -> None:
        nonlocal points
        points -= n
        reasons.append(why)

    if f["topics"]:
        q = f["questions"]
        take(min(30, 15 + 3 * q), f"{q} question{'s' if q != 1 else ''} the assistants couldn't answer point here (Signal)")
    last = max([x for x in (_sn_time(a.sn_updated), a.reviewed_at) if x], default=None)
    days = (t - last).days if last else None
    if days is not None and days > STALE_DAYS:
        take(25, f"Not updated or reviewed in {days // 365} year{'s' if days >= 730 else ''}" if days >= 730 else "Not updated or reviewed in over a year")
    elif days is not None and days > STALE_DAYS // 2:
        take(10, "Not updated or reviewed in over six months")
    vt = _valid_to(a.valid_to)
    if vt and vt < today:
        take(20, f"Past its valid-to date ({vt.isoformat()})")
    if a.review_due and a.review_due < today:
        take(15, f"Review was due {a.review_due.isoformat()}")
    votes = f["helpful"] + f["not_helpful"]
    if votes >= MIN_VOTES and f["not_helpful"] / votes >= 0.4:
        take(round(25 * f["not_helpful"] / votes), f"{f['not_helpful']} of {votes} visitors said it didn't help")
    if f["open_feedback"]:
        n = f["open_feedback"]
        take(min(20, 8 * n), f"{n} comment{'s' if n != 1 else ''} or request{'s' if n != 1 else ''} from visitors not answered yet")
    if f["last_try"] == "no":
        take(15, "The chatbot didn't answer from this article when last tried")
    elif f["last_try"] == "partly":
        take(7, "The chatbot only partly used this article when last tried")
    points = max(0, points)
    return {"score": points, "level": level(points), "reasons": reasons}


def one(db: Session, a: SnArticle) -> dict | None:
    """Health of one article, for its page. None when it isn't live (a draft has no health yet)."""
    if a.status not in LIVE:
        return None
    f = facts(db, db.get(Chatbot, a.chatbot_id), {a.id})[a.id]
    return score(a, f) | {"facts": _public(f)}


def _public(f: dict) -> dict:
    return {k: f[k] for k in ("views", "helpful", "not_helpful", "open_feedback", "topics", "questions", "last_try")}


def report(db: Session, bot: Chatbot, cats: set[int] | None, user: User | None = None, mine: bool = False, limit: int = 60) -> dict:
    """Every live article's health: the counts, and the ones to look at first with why."""
    arts = db.scalars(select(SnArticle).options(*sn.no_text()).where(SnArticle.chatbot_id == bot.id, article_in(cats),
                                                                     SnArticle.status.in_(LIVE))).all()
    f = facts(db, bot, {a.id for a in arts})
    today = now().date()
    names = dict(db.execute(select(User.id, User.name)).all())
    rows = []
    for a in arts:
        s = score(a, f[a.id], today)
        rows.append({"id": a.id, "number": a.number, "title": a.title or a.p_title or "Untitled", **s, "owner_id": a.owner_id,
                     "owner": names.get(a.owner_id), "review_due": a.review_due, "overdue": bool(a.review_due and a.review_due < today),
                     **_public(f[a.id])})
    counts = {k: sum(1 for r in rows if r["level"] == k) for k in ("good", "watch", "attention")}
    due_soon = sum(1 for r in rows if r["review_due"] and today <= r["review_due"] <= today + timedelta(days=30))
    shown = [r for r in rows if r["reasons"] and (not mine or (user and r["owner_id"] == user.id))]
    shown.sort(key=lambda r: (r["score"], -r["questions"], r["title"]))
    return {"total": len(rows), "counts": counts, "average": round(sum(r["score"] for r in rows) / len(rows)) if rows else None,
            "no_owner": sum(1 for r in rows if not r["owner_id"]), "overdue": sum(1 for r in rows if r["overdue"]), "due_soon": due_soon,
            "mine": sum(1 for r in rows if user and r["owner_id"] == user.id and r["reasons"]),
            "articles": shown[:limit], "more": max(0, len(shown) - limit)}


def people(db: Session, bot: Chatbot) -> list[dict]:
    """Who can own an article of this KB: everyone who can open it."""
    return [{"id": u.id, "name": u.name} for u in db.scalars(select(User).order_by(User.name)) if allowed_cats(db, u, bot.id) != set()]


def set_care(db: Session, a: SnArticle, actor: str, fields: dict) -> None:
    """Owner and review-by date. `fields` holds only what was sent: None clears."""
    before = {"owner_id": a.owner_id, "review_due": a.review_due.isoformat() if a.review_due else None}
    if "owner_id" in fields:
        uid = fields["owner_id"]
        if uid is not None and (db.get(User, uid) is None or allowed_cats(db, db.get(User, uid), a.chatbot_id) == set()):
            raise sn.SnError("That person can't open this knowledge base.")
        a.owner_id = uid
    if "review_due" in fields:
        a.review_due = fields["review_due"]
    after = {"owner_id": a.owner_id, "review_due": a.review_due.isoformat() if a.review_due else None}
    if after != before:
        sn.log(db, a, "care_changed", actor, before=before, after=after)
    if a.owner_id and a.owner_id != before["owner_id"]:
        from . import notices
        notices.send(db, [a.owner_id], "owner", f"{actor} made you the owner of {a.number + ' · ' if a.number else ''}{a.title or a.p_title or 'an article'}",
                     "You hear about visitor comments, Signal topics and re-checks on it.",
                     f"/{db.get(Chatbot, a.chatbot_id).key}/servicenow/article/{a.id}", skip=notices.named(db, actor))
