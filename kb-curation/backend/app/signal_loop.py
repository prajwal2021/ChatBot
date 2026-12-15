"""Signal's loop back into the knowledge base: from a topic to an article, and from a published article back to the topic.

A topic says what people asked that the assistants couldn't answer. Here an SME ties it to the article that should
answer it (an existing one, or a new draft started from AgentScope's suggested answer), the article goes through the
usual review and publish, and once the live chatbot has it the topic's own questions are asked again. The result is
kept on the topic: fixed, or which questions still fail. Runs by hand from the topic, and on its own after each refresh
for topics whose article was published since they were last checked."""
from __future__ import annotations

import logging
import re
import threading
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ai, chat_test, servicenow as sn
from . import work_core as core
from .config import CHATBOT_API_URL
from .db import SessionLocal, get_db
from .models import Chatbot, SnArticle, SnCategory, User, now
from .signal_models import SignalItem, SignalTopic
from .users import actor, current_user
from .work_models import WorkIssue

router = APIRouter(prefix="/api/signal", dependencies=[Depends(current_user)])
log = logging.getLogger(__name__)

MAX_QUESTIONS = 5            # how many of a topic's questions are asked again
AUTO_PER_RUN = 5             # topics re-checked on their own after one refresh
_running: set[int] = set()
_STOP = set("a an and are as at be but by can do does for from have how i if in is it my of on or our the there to was what when "
            "where which who why will with you your about me we they this that".split())


def _topic(db: Session, user: User, tid: int) -> SignalTopic:
    from .signal_api import _topic as get
    return get(db, user, tid)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower()) if w not in _STOP}


def _questions(db: Session, t: SignalTopic) -> list[SignalItem]:
    return list(db.scalars(select(SignalItem).where(SignalItem.topic_id == t.id).order_by(SignalItem.asked_at.desc().nulls_last())))


def suggested(items: list[SignalItem]) -> str:
    return next((i.suggested_answer.strip() for i in items if (i.suggested_answer or "").strip()), "")


# ── the article behind a topic ─────────────────────────────────────────────────

def article_info(db: Session, t: SignalTopic) -> dict | None:
    a = db.get(SnArticle, t.article_id) if t.article_id else None
    if a is None:
        return None
    bot = db.get(Chatbot, a.chatbot_id)
    title = a.title or a.p_title or "Untitled"
    waiting = sn.has_proposal(a)
    stage = a.status if a.status != "published" else (f"change in {a.p_stage or 'draft'}" if waiting else "published")
    live = chat_test.subject_state(db, bot, a) if a.status == "published" else None
    return {"id": a.id, "number": a.number, "title": title, "status": a.status, "stage": stage, "waiting": waiting, "kb": bot.key,
            "in_chatbot": bool(live and live["state"] == "in"), "chatbot_note": live["message"] if live else
            "The chatbot gets this article once it is published and released."}


def candidates(db: Session, t: SignalTopic, q: str = "", limit: int = 8) -> list[dict]:
    """Articles of the topic's KB that look like they are about it: shared words with the topic's title and questions,
    a title match counting most. `q` searches instead."""
    if t.chatbot_id is None:
        return []
    rows = db.execute(select(SnArticle.id, SnArticle.number, SnArticle.title, SnArticle.p_title, SnArticle.status, SnArticle.content)
                      .where(SnArticle.chatbot_id == t.chatbot_id, SnArticle.status != "retired")).all()
    if q.strip():
        want = _words(q) or {q.strip().lower()}
    else:
        want = _words(t.title) | set().union(*[_words(i.question) for i in _questions(db, t)[:10]] or [set()])
    out = []
    for aid, number, title, p_title, status, content in rows:
        name = title or p_title or ""
        if q.strip() and q.strip().lower() in f"{number or ''} {name}".lower():
            score = 100.0
        else:
            score = 3 * len(want & _words(name)) + len(want & _words((content or "")[:6000])) / 4
        if score >= (1 if q.strip() else 3):
            out.append((score, {"id": aid, "number": number, "title": name or "Untitled", "status": status}))
    out.sort(key=lambda x: -x[0])
    return [d for _, d in out[:limit]]


@router.get("/topics/{tid}/articles")
def topic_articles(tid: int, q: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    t = _topic(db, user, tid)
    cats = [{"id": c.id, "path": c.path} for c in db.scalars(select(SnCategory).where(SnCategory.chatbot_id == t.chatbot_id)
                                                             .order_by(SnCategory.path))] if t.chatbot_id else []
    return {"articles": candidates(db, t, q), "categories": cats, "suggested_answer": suggested(_questions(db, t))}


class LinkBody(BaseModel):
    article_id: int | None = None


@router.post("/topics/{tid}/article")
def link_article(tid: int, body: LinkBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Say which article should answer this topic (or take the link away)."""
    t = _topic(db, user, tid)
    if body.article_id is not None:
        a = db.get(SnArticle, body.article_id)
        if a is None or a.chatbot_id != t.chatbot_id:
            raise HTTPException(404, "Article not found in this knowledge base")
    if t.article_id != body.article_id:
        t.article_id, t.recheck, t.rechecked_at = body.article_id, {}, None
        if body.article_id is not None and a.owner_id:
            from . import notices
            notices.send(db, [a.owner_id], "signal", f"A Signal topic points at your article: {t.title}",
                         "People asked questions the assistants couldn't answer, and this article should answer them.",
                         f"/{db.get(Chatbot, a.chatbot_id).key}/signal", skip=user.id)
    db.commit()
    return {"article": article_info(db, t)}


class DraftBody(BaseModel):
    category_id: int | None = None
    title: str | None = None


def draft_text(t: SignalTopic, items: list[SignalItem]) -> str:
    best = suggested(items)
    asked = "\n".join(f"- {i.question.strip()[:200]}" for i in items[:5])
    if best:
        return best
    return f"Write the answer here. People asked:\n{asked}"


@router.post("/topics/{tid}/draft")
def draft_article(tid: int, body: DraftBody, user: User = Depends(current_user), who: str = Depends(actor), db: Session = Depends(get_db)):
    """Start the fix in the knowledge base. With no article tied to the topic: a new draft article from the suggested
    answer. With one: a pending change on it, the suggested answer added under its text. Either way a draft for a
    person to check and send through review; nothing is published here."""
    t = _topic(db, user, tid)
    bot = db.get(Chatbot, t.chatbot_id) if t.chatbot_id else None
    if bot is None:
        raise HTTPException(400, "This topic belongs to an agent with no knowledge base here.")
    items = _questions(db, t)
    a = db.get(SnArticle, t.article_id) if t.article_id else None
    try:
        if a is None:
            a = sn.create_article(db, bot, who, title=(body.title or t.title).strip()[:200], content=draft_text(t, items),
                                  category_id=body.category_id, flags=[], review=False)
            a.p_reason = f"Started from Signal topic “{t.title}”: {len(items)} question{'s' if len(items) != 1 else ''} the assistants couldn't answer."
            sn.record(db, bot.id, "created", who, f"Created “{a.p_title}” as a draft from a Signal topic", article_id=a.id)
            t.article_id = a.id
        else:
            best = suggested(items)
            if not best:
                raise HTTPException(400, "There is no suggested answer to add. Open the article and edit it.")
            _, text = sn.current_text(a)
            if best in (text or ""):
                raise HTTPException(409, "The article's draft already holds the suggested answer.")
            sn.edit(db, a, who, content=f"{(text or '').rstrip()}\n\n{best}")
            a.p_reason = a.p_reason or f"Suggested answer added from Signal topic “{t.title}”."
            sn.record(db, bot.id, "edited", who, f"Added a suggested answer to “{a.title or a.p_title}” from a Signal topic", article_id=a.id)
    except sn.SnError as e:
        raise HTTPException(400, str(e))
    t.recheck, t.rechecked_at = {}, None
    if t.issue_id and (it := db.get(WorkIssue, t.issue_id)):
        core.add_comment(db, core.Ctx(user, origin="app", via="Signal"), it,
                         f"A draft is in KB Curation: {a.number or 'new article'} “{a.p_title or a.title}” ({bot.name}). It needs review and publishing.")
    db.commit()
    return {"article": article_info(db, t)}


# ── asking the topic's questions again ─────────────────────────────────────────

JUDGE = """You check whether a chatbot's answer now answers a question it failed before.
Reply with JSON only: {"verdict": "answered" | "partly" | "not", "reason": "<one short sentence>"}.
"answered": it gives the person what they asked for. "partly": it helps but leaves out part of what was asked.
"not": it says it doesn't know, sends them elsewhere without answering, or answers something else.
When an article is given, an answer that contradicts the article is "not"."""


def judge(question: str, answer: str, article: tuple[str, str] | None) -> dict:
    if not answer:
        return {"verdict": "not", "reason": "The chatbot gave no answer."}
    if not ai.enabled():
        return {"verdict": None, "reason": "Not judged: the AI is off."}
    prompt = f"Question: {question}\n\nChatbot's answer:\n{answer[:6000]}"
    if article:
        prompt = f"Article that should answer it: {article[0]}\n\n{article[1][:10000]}\n\n" + prompt
    try:
        d = ai.ask_json(JUDGE, prompt, kind="small", max_tokens=300, timeout=60)
    except Exception:  # noqa: BLE001
        return {"verdict": None, "reason": "Not judged: the AI could not be reached."}
    v = d.get("verdict") if d.get("verdict") in ("answered", "partly", "not") else None
    return {"verdict": v, "reason": str(d.get("reason") or "")[:400]}


def _ask(key: str, question: str) -> str:
    return chat_test._ask_chatbot(key, chat_test.TryIn(message=question[:4000]))


def recheck(tid: int, by: str) -> dict | None:
    """Ask the live chatbot the topic's latest questions and keep the verdicts on the topic. Its own database session:
    the chatbot can take a minute per question."""
    with SessionLocal() as db:
        t = db.get(SignalTopic, tid)
        bot = db.get(Chatbot, t.chatbot_id) if t and t.chatbot_id else None
        if t is None or bot is None:
            return None
        seen, questions = set(), []
        for i in _questions(db, t):
            k = " ".join(i.question.lower().split())
            if k and k not in seen:
                seen.add(k)
                questions.append(i.question.strip())
        a = db.get(SnArticle, t.article_id) if t.article_id else None
        subject = sn.current_text(a) if a is not None and a.status == "published" and not sn.has_proposal(a) else \
            ((a.title or "", a.content or "") if a is not None and a.content else None)
        key, version = bot.key, chat_test.freshness(db, bot).get("chatbot_version")
    results = []
    for q in questions[:MAX_QUESTIONS]:
        try:
            answer = _ask(key, q)
        except HTTPException as e:
            results.append({"question": q, "answer": "", "verdict": None, "reason": str(e.detail)})
            continue
        results.append({"question": q, "answer": answer[:4000], **judge(q, answer, subject)})
    judged = [r for r in results if r["verdict"]]
    out = {"at": now().isoformat(), "by": by, "chatbot_version": version, "results": results, "total": len(results),
           "fixed": sum(1 for r in judged if r["verdict"] == "answered"), "judged": len(judged)}
    with SessionLocal() as db:
        t = db.get(SignalTopic, tid)
        if t is None:
            return None
        t.recheck, t.rechecked_at = out, now()
        to_release_check(db, t, out)
        from . import notices
        a = db.get(SnArticle, t.article_id) if t.article_id else None
        it = db.get(WorkIssue, t.issue_id) if t.issue_id else None
        bot = db.get(Chatbot, t.chatbot_id)
        notices.send(db, [a.owner_id if a else None, it.assignee_id if it else None, notices.named(db, t.filed_by)], "recheck",
                     f"Asked again: {out['fixed']} of {out['total']} answered for “{t.title}”",
                     "The chatbot now answers every question." if verified(out) else "Some questions still aren't answered. Open the topic to see which.",
                     f"/{bot.key}/signal" if bot else "", skip=notices.named(db, by))
        if t.issue_id and (it := db.get(WorkIssue, t.issue_id)) and (u := db.scalar(select(User).where(User.is_admin.is_(True)).order_by(User.id).limit(1))):
            verdict = "all answered now" if verified(out) else f"{out['fixed']} of {out['total']} answered"
            core.add_comment(db, core.Ctx(u, origin="app", via="Signal"), it,
                             f"Signal asked the chatbot this topic's questions again ({by}): {verdict}.")
        db.commit()
    return out


def to_release_check(db: Session, t: SignalTopic, out: dict) -> int:
    """What the chatbot now answers joins the release check's test questions, with that answer as the reference, so a
    later version can't quietly lose it. Questions already there are left alone."""
    from .gate_models import GateQuestion
    have = {" ".join(q.lower().split()) for q in db.scalars(select(GateQuestion.question).where(GateQuestion.chatbot_id == t.chatbot_id))}
    n = 0
    for r in out.get("results") or []:
        key = " ".join((r.get("question") or "").lower().split())
        if r.get("verdict") != "answered" or not (r.get("answer") or "").strip() or not key or key in have:
            continue
        have.add(key)
        db.add(GateQuestion(chatbot_id=t.chatbot_id, question=r["question"].strip(), expect="answer", reference=r["answer"].strip(),
                            note=f"From Signal topic “{t.title}”: the chatbot answered this after the fix.", source="Signal", created_by="Signal"))
        n += 1
    return n


def verified(r: dict | None) -> bool:
    """Every re-asked question was judged answered."""
    return bool(r and r.get("total") and r.get("judged") == r.get("total") and r.get("fixed") == r.get("total"))


def _run(tid: int, by: str) -> None:
    try:
        recheck(tid, by)
    except Exception:  # noqa: BLE001
        log.exception("Signal: re-check of topic %s failed", tid)
    finally:
        _running.discard(tid)


def start(tid: int, by: str) -> bool:
    if tid in _running:
        return False
    _running.add(tid)
    threading.Thread(target=_run, args=(tid, by), name=f"signal-recheck-{tid}", daemon=True).start()
    return True


def is_running(tid: int) -> bool:
    return tid in _running


@router.post("/topics/{tid}/recheck")
def recheck_now(tid: int, user: User = Depends(current_user), who: str = Depends(actor), db: Session = Depends(get_db)):
    t = _topic(db, user, tid)
    if t.chatbot_id is None:
        raise HTTPException(400, "This topic belongs to an agent with no knowledge base here.")
    if not CHATBOT_API_URL:
        raise HTTPException(503, "The chatbot's address isn't set up in KB Curation (CHATBOT_API_URL).")
    return {"started": start(t.id, who), "running": True}


def due(db: Session, t: SignalTopic) -> bool:
    """The topic's article was published after the last check, and the live chatbot has that text."""
    a = db.get(SnArticle, t.article_id) if t.article_id else None
    if a is None or a.status != "published" or sn.has_proposal(a) or a.reviewed_at is None:
        return False
    if t.rechecked_at and t.rechecked_at >= a.reviewed_at:
        return False
    bot = db.get(Chatbot, a.chatbot_id)
    return chat_test.subject_state(db, bot, a)["state"] == "in" and chat_test.freshness(db, bot).get("state") == "current"


def auto(db: Session) -> int:
    """After a refresh: re-check the topics whose fix has reached the chatbot. Returns how many were started."""
    if not CHATBOT_API_URL:
        return 0
    n = 0
    for t in db.scalars(select(SignalTopic).where(SignalTopic.article_id.is_not(None), SignalTopic.status != "dismissed")):
        if n >= AUTO_PER_RUN:
            break
        if due(db, t) and start(t.id, "Signal"):
            n += 1
    return n


# ── the topic behind a Worklog issue ───────────────────────────────────────────

def for_issue(db: Session, issue_id: int) -> dict | None:
    """What a Worklog issue page shows about the Signal topic it was filed from."""
    t = db.scalar(select(SignalTopic).where(SignalTopic.issue_id == issue_id))
    if t is None:
        return None
    bot = db.get(Chatbot, t.chatbot_id) if t.chatbot_id else None
    items = _questions(db, t)
    last = max((i.asked_at for i in items if i.asked_at), default=None)
    r = t.recheck or {}
    return {"id": t.id, "title": t.title, "kb": bot.key if bot else None, "kb_name": bot.name if bot else "Other phone agents",
            "questions": len(items), "last_asked_at": last.isoformat() if isinstance(last, datetime) else None,
            "article": article_info(db, t), "recheck": {k: r.get(k) for k in ("at", "fixed", "total", "judged")} if r else None,
            "verified": verified(r)}
