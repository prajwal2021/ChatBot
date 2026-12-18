"""Signal: what people asked that the assistants couldn't answer well, as topics to fix.

AgentScope judges every chatbot answer and every voice turn (K-12, TTU Online, LMS, the ElevenLabs and Numen phone
agents). Its feed lists the ones it found lacking: the KB doesn't have it, the right passage wasn't used, the answer
left out what was asked. Signal copies those here (items), groups similar questions into topics per knowledge base
(by meaning, with the same embeddings Personal KB uses), lets the AI name each topic, and ranks them by how often they
come up. From a topic an SME files a Worklog issue with the questions and AgentScope's suggested answer attached; when
that issue is done the topic shows as resolved, and questions that keep arriving after that say whether it really is.

AGENTSCOPE_API_URL and AGENTSCOPE_SERVICE_TOKEN turn it on; it refreshes every SIGNAL_EVERY_MINUTES (60).
"""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta

import httpx
import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import ai, personal
from . import work_core as core
from .config import AGENTSCOPE_API_URL, AGENTSCOPE_SERVICE_TOKEN, SIGNAL_EVERY_MINUTES, SIGNAL_SIMILARITY
from .db import SessionLocal, get_db
from .models import Chatbot, User, now
from .signal_models import SignalItem, SignalTopic
from .users import allowed_cats, can_work, current_user
from .work_models import WorkIssue, WorkProject

router = APIRouter(prefix="/api/signal", dependencies=[Depends(current_user)])

LABELS = {"kb_gap": "Not in the KB", "retrieval_failure": "In the KB, not used", "incomplete": "Incomplete",
          "hallucination": "Unsupported fact", "intent_mismatch": "Missed the question",
          "escalation_needed": "Should have gone to a person"}
CHANNEL = {"ttu_chatbot": "Chat", "elevenlabs": "Phone (ElevenLabs)", "numen": "Phone (Numen)"}

_lock = threading.Lock()
_state = {"last_run": None, "last_error": None, "running": False}


# ── which knowledge base an agent answers from ─────────────────────────────────

def _flat(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def kb_key_for(agent: str, kbs: dict[str, str] | None = None) -> str | None:
    """The KB Curation chatbot key an AgentScope agent answers from: the chatbots by their id, the phone agents by
    name ("TTU K-12", "Ava - TTU Online"). kbs ({key: name}, the knowledge bases here) also finds the ones added
    later, such as Career Learning Academy, by key or name. Graduate and 10K have no KB here (None)."""
    a = (agent or "").lower()
    if a in ("k12", "ttu-online", "lms") or (kbs and a in kbs):
        return a
    flat = _flat(a)
    # a knowledge base's own key or name inside the agent's name, the longest first ("Ava - Career Learning Academy")
    names = sorted(((_flat(n), k) for k, n in (kbs or {}).items() for n in (k, n or "")), key=lambda x: -len(x[0]))
    for n, k in names:
        if len(n) >= 6 and n in flat:
            return k

    if "k12" in flat:
        return "k12"
    if "online" in flat:
        return "ttu-online"
    if "lms" in flat or "learningmanagement" in flat:
        return "lms"
    return None


# ── pull from AgentScope ───────────────────────────────────────────────────────

# A phone caller's "No, thank you." or "Yes, please." can be flagged (the agent's reply was judged), but it says nothing
# about what the KB lacks. Only these words: no question left once they're gone → not a Signal item.
CHATTER = set("""yes yeah yep yup ya no nope nah ok okay okey sure please thanks thank thankyou you that thats that's it
is all im i'm i am good fine great perfect alright right both bye goodbye have a an nice great day so much very
appreciate it for now um uh hmm mm oh hi hello hey there flag test testing done nothing else just wait sorry
still here looking checking hold on one minute second moment""".split())


def is_chatter(question: str) -> bool:
    words = re.findall(r"[a-z']+", (question or "").lower())
    return not [w for w in words if w.strip("'") not in CHATTER]


def _parse_ts(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    from datetime import timezone
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def fetch_feed() -> list[dict]:
    """Every item on AgentScope's feed, page by page."""
    out: list[dict] = []
    after = None
    with httpx.Client(timeout=60, headers={"Authorization": f"Bearer {AGENTSCOPE_SERVICE_TOKEN}"}) as client:
        for _ in range(200):
            r = client.get(f"{AGENTSCOPE_API_URL}/signal/items", params={"limit": 1000, **({"after_id": after} if after else {})})
            r.raise_for_status()
            data = r.json()
            out += data.get("items") or []
            after = data.get("next_after_id")
            if not after:
                break
    return out


def pull(db: Session, feed: list[dict] | None = None) -> dict:
    """Copy the feed in: new items added, re-evaluated ones updated, and ones AgentScope no longer flags removed
    (unless they belong to a filed topic, whose record stays)."""
    feed = fetch_feed() if feed is None else feed
    all_bots = list(db.scalars(select(Chatbot)))
    bots = {b.key: b.id for b in all_bots}
    kbs = {b.key: b.name for b in all_bots}
    run = (db.scalar(select(func.max(SignalItem.seen_run))) or 0) + 1      # this pull's number
    existing = {i.ext_id: i for i in db.scalars(select(SignalItem))}
    filed_before = set(db.scalars(select(SignalTopic.id).where(SignalTopic.status == "filed")))   # an issue tracks them: left as they are
    added = updated = 0
    for f in feed:
        ext = str(f.get("id") or "")
        if not ext or not (f.get("question") or "").strip() or is_chatter(f.get("question") or ""):
            continue                       # left out, so an item already here for it is removed below
        values = dict(trace_id=str(f.get("trace_id") or "")[:160], source=str(f.get("source") or "")[:20],
                      agent=str(f.get("agent") or "")[:120], chatbot_id=bots.get(kb_key_for(f.get("agent") or "", kbs)),
                      asked_at=_parse_ts(f.get("asked_at")), question=f.get("question") or "", answer=f.get("answer") or "",
                      failure_type=str(f.get("failure_type") or "")[:30], root_cause=f.get("root_cause") or "",
                      suggested_answer=f.get("suggested_answer") or "", seen_run=run)
        item = existing.get(ext)
        if item is None:
            db.add(SignalItem(ext_id=ext, **values))
            added += 1
        else:
            if item.question != values["question"]:
                item.embedding, item.topic_id = None, (item.topic_id if item.pinned else None)
            elif item.chatbot_id != values["chatbot_id"] and not item.pinned and item.topic_id not in filed_before:
                item.topic_id = None             # now known to answer from another KB: grouped again with that KB's topics
            for k, v in values.items():
                setattr(item, k, v)
            updated += 1
    db.flush()
    filed = set(db.scalars(select(SignalTopic.id).where(SignalTopic.status == "filed")))
    removed = 0
    for item in existing.values():
        if item.seen_run != run and item.topic_id not in filed:
            db.delete(item)
            removed += 1
    db.commit()
    return {"added": added, "updated": updated, "removed": removed}


# ── topics ─────────────────────────────────────────────────────────────────────

WORD = re.compile(r"[a-z0-9]+")


def _words(text: str) -> set[str]:
    return {w for w in WORD.findall((text or "").lower()) if w not in personal.STOP and len(w) > 2}


def _vec(b: bytes | None) -> np.ndarray | None:
    return np.frombuffer(b, dtype=np.float32) if b else None


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n else v


def cluster(db: Session) -> int:
    """Put every item without a topic into the closest topic of the same KB, or start a new one. Closeness is the
    cosine of the question embeddings (SIGNAL_SIMILARITY); without the AI, shared words (Jaccard >= 0.5)."""
    loose = list(db.scalars(select(SignalItem).where(SignalItem.topic_id.is_(None)).order_by(SignalItem.asked_at)))
    if not loose:
        return 0
    need = [i for i in loose if i.embedding is None]
    vecs = personal.embed([i.question for i in need]) if need else []
    for i, v in zip(need, vecs or []):
        i.embedding = _unit(v).astype(np.float32).tobytes()

    topics = list(db.scalars(select(SignalTopic)))
    members: dict[int, list[SignalItem]] = {}
    for it in db.scalars(select(SignalItem).where(SignalItem.topic_id.is_not(None))):
        members.setdefault(it.topic_id, []).append(it)

    for item in loose:
        v = _vec(item.embedding)
        best, score = None, 0.0
        for t in topics:
            if t.chatbot_id != item.chatbot_id:      # a dismissed topic still takes its new questions
                continue
            if v is not None and t.centroid:
                s = float(np.dot(v, _vec(t.centroid)))
                ok = s >= SIGNAL_SIMILARITY
            else:
                words = _words(item.question)
                pool = set().union(*(_words(m.question) for m in members.get(t.id, [])[:20])) if members.get(t.id) else set()
                s = len(words & pool) / max(len(words | pool), 1)
                ok = s >= 0.5
            if ok and s > score:
                best, score = t, s
        if best is None:
            best = SignalTopic(chatbot_id=item.chatbot_id, title=item.question[:120], status="open",
                               centroid=item.embedding)
            db.add(best)
            db.flush()
            topics.append(best)
        else:
            if v is not None:
                group = members.get(best.id, [])
                prev = _vec(best.centroid) if best.centroid else v
                best.centroid = _unit(prev * len(group) + v).astype(np.float32).tobytes()
            best.named = False
        item.topic_id = best.id
        members.setdefault(best.id, []).append(item)
    db.commit()
    return len(loose)


NAME_SYSTEM = """You name groups of questions that people asked Texas Tech University's student-support assistants and
that the assistants could not answer well. For each group write:
- title: 3 to 8 words naming the subject, the way a KB editor would ("SAT and ACT testing dates",
  "Parent portal account setup"). Plain words, no quotes, no trailing period.
- summary: one sentence saying what people want to know.
Answer with JSON only: {"topics": [{"id": <id>, "title": "...", "summary": "..."}]}"""


def name_topics(db: Session, limit: int = 60) -> int:
    """Let the AI title the topics whose questions changed since they were last named (one call per 20 topics)."""
    if not ai.enabled():
        return 0
    # biggest first; a topic of one question keeps that question as its title
    size = (select(SignalItem.topic_id, func.count(SignalItem.id).label("n")).group_by(SignalItem.topic_id).subquery())
    todo = list(db.scalars(select(SignalTopic).join(size, size.c.topic_id == SignalTopic.id)
                           .where(SignalTopic.named.is_(False), size.c.n >= 2).order_by(size.c.n.desc()).limit(limit)))
    done = 0
    for i in range(0, len(todo), 20):
        batch = todo[i:i + 20]
        blocks = []
        for t in batch:
            qs = db.scalars(select(SignalItem.question).where(SignalItem.topic_id == t.id)
                            .order_by(SignalItem.asked_at.desc()).limit(8)).all()
            blocks.append(f"Group {t.id}:\n" + "\n".join(f"- {q[:220]}" for q in qs))
        try:
            out = ai.ask_json(NAME_SYSTEM, "\n\n".join(blocks), kind="small", max_tokens=3000)
        except ai.AIError:
            break
        by_id = {t.id: t for t in batch}
        for row in out.get("topics") or []:
            t = by_id.get(row.get("id"))
            if t and (row.get("title") or "").strip():
                t.title = row["title"].strip()[:200]
                t.summary = (row.get("summary") or "").strip()[:500]
                t.named = True
                done += 1
    db.commit()
    return done


def regroup(db: Session) -> dict:
    """Group the open topics again, e.g. after SIGNAL_SIMILARITY changed. Filed and dismissed topics, and questions a
    person moved (pinned), stay as they are. Run: python -c "from app import signal_api as s; s.regroup_now()"."""
    open_ids = set(db.scalars(select(SignalTopic.id).where(SignalTopic.status == "open")))
    loose = 0
    for it in db.scalars(select(SignalItem).where(SignalItem.topic_id.in_(open_ids), SignalItem.pinned.is_(False))):
        it.topic_id = None
        loose += 1
    db.flush()
    keep = set(db.scalars(select(SignalItem.topic_id).where(SignalItem.topic_id.in_(open_ids)).distinct()))
    for t in db.scalars(select(SignalTopic).where(SignalTopic.id.in_(open_ids - keep))):
        db.delete(t)
    db.commit()
    return {"regrouped": loose, "clustered": cluster(db), "topics": db.scalar(select(func.count(SignalTopic.id)))}


def regroup_now() -> dict:
    with SessionLocal() as db:
        return regroup(db)


def refresh(db: Session) -> dict:
    """Pull, cluster and name: what the schedule runs."""
    got = pull(db)
    got["clustered"] = cluster(db)
    got["named"] = name_topics(db)
    prune(db)
    return got


def prune(db: Session) -> None:
    """A topic left with no questions (all re-judged as fine, or moved away) goes, unless an issue tracks it."""
    for t in db.scalars(select(SignalTopic).where(SignalTopic.status != "filed")):
        if not db.scalar(select(func.count(SignalItem.id)).where(SignalItem.topic_id == t.id)):
            db.delete(t)
    db.commit()


def enabled() -> bool:
    return bool(AGENTSCOPE_API_URL and AGENTSCOPE_SERVICE_TOKEN)


def run_once() -> dict:
    with _lock:
        if _state["running"]:
            return {"skipped": "already running"}
        _state["running"] = True
    try:
        with SessionLocal() as db:
            result = refresh(db)
            from . import signal_loop
            result["rechecks_started"] = signal_loop.auto(db)
        _state.update(last_run=now().isoformat(), last_error=None)
        return result
    except Exception as e:  # noqa: BLE001  (the schedule must keep going; the page shows the error)
        _state.update(last_error=str(e)[:300])
        return {"error": str(e)[:300]}
    finally:
        _state["running"] = False


def _schedule() -> None:
    time.sleep(30)
    while True:
        run_once()
        time.sleep(max(SIGNAL_EVERY_MINUTES, 5) * 60)


def start_background() -> None:
    if enabled() and SIGNAL_EVERY_MINUTES > 0:
        threading.Thread(target=_schedule, name="signal", daemon=True).start()


# ── who may see what ───────────────────────────────────────────────────────────

def _bots(db: Session, user: User) -> list[Chatbot]:
    """The KBs whose gaps this person sees: the ones they can open whole (an admin: all)."""
    return [b for b in db.scalars(select(Chatbot).order_by(Chatbot.id)) if allowed_cats(db, user, b.id) is None]


def _topic(db: Session, user: User, tid: int) -> SignalTopic:
    t = db.get(SignalTopic, tid)
    if t is None or not _can_see(db, user, t.chatbot_id):
        raise HTTPException(404, "Topic not found")
    return t


def _can_see(db: Session, user: User, chatbot_id: int | None) -> bool:
    if chatbot_id is None:
        return bool(user.is_admin)          # phone agents with no KB here: admins
    return allowed_cats(db, user, chatbot_id) is None


# ── views ──────────────────────────────────────────────────────────────────────

def _issue_info(db: Session, issue_id: int | None) -> dict | None:
    if not issue_id:
        return None
    it = db.get(WorkIssue, issue_id)
    if it is None:
        return None
    p = db.get(WorkProject, it.project_id)
    return {"id": it.id, "key": f"{p.key}-{it.number}" if p else str(it.number), "status": it.status,
            "status_label": core.LABEL.get(it.status, it.status), "done": core.CATEGORY.get(it.status) == "done",
            "done_at": it.done_at.isoformat() if it.done_at else None, "title": it.title}


def topic_dict(db: Session, t: SignalTopic, since: datetime | None, items: list[SignalItem] | None = None) -> dict:
    items = items if items is not None else list(db.scalars(select(SignalItem).where(SignalItem.topic_id == t.id)))
    recent = [i for i in items if since is None or (i.asked_at and i.asked_at >= since)]
    issue = _issue_info(db, t.issue_id)
    status = t.status
    after = 0
    from . import signal_loop as loop
    fixed = loop.verified(t.recheck) and t.status != "dismissed"
    if issue and issue["done"]:
        status = "resolved"
        done_at = _parse_ts(issue["done_at"])
        after = sum(1 for i in items if done_at and i.asked_at and i.asked_at > done_at)
    elif fixed:                                   # the chatbot now answers every question that was asked again
        status = "resolved"
        after = sum(1 for i in items if t.rechecked_at and i.asked_at and i.asked_at > t.rechecked_at)
    kinds: dict[str, int] = {}
    channels: dict[str, int] = {}
    for i in items:
        kinds[i.failure_type] = kinds.get(i.failure_type, 0) + 1
        channels[CHANNEL.get(i.source, i.source)] = channels.get(CHANNEL.get(i.source, i.source), 0) + 1
    last = max((i.asked_at for i in items if i.asked_at), default=None)
    first = min((i.asked_at for i in items if i.asked_at), default=None)
    return {"id": t.id, "chatbot_id": t.chatbot_id, "title": t.title, "summary": t.summary, "status": status,
            "count": len(items), "recent": len(recent), "last_asked_at": last.isoformat() if last else None,
            "first_asked_at": first.isoformat() if first else None, "kinds": kinds, "channels": channels,
            "gap": kinds.get("kb_gap", 0), "issue": issue, "asked_after_resolved": after,
            "filed_by": t.filed_by, "filed_at": t.filed_at.isoformat() if t.filed_at else None,
            "dismissed_by": t.dismissed_by, "dismissed_reason": t.dismissed_reason,
            "article": loop.article_info(db, t) if t.article_id else None, "recheck": t.recheck or None, "verified": fixed,
            "rechecking": loop.is_running(t.id),
            "sample": next((i.question for i in sorted(items, key=lambda x: x.asked_at or now(), reverse=True)), "")}


def item_dict(i: SignalItem) -> dict:
    return {"id": i.id, "question": i.question, "answer": i.answer, "agent": i.agent,
            "channel": CHANNEL.get(i.source, i.source), "asked_at": i.asked_at.isoformat() if i.asked_at else None,
            "failure_type": i.failure_type, "failure_label": LABELS.get(i.failure_type, i.failure_type),
            "root_cause": i.root_cause, "suggested_answer": i.suggested_answer, "topic_id": i.topic_id, "pinned": i.pinned}


@router.get("/overview")
def overview(days: int = 30, user: User = Depends(current_user), db: Session = Depends(get_db)):
    since = now() - timedelta(days=days)
    bots = _bots(db, user)
    groups = [{"id": b.id, "key": b.key, "name": b.name} for b in bots]
    if user.is_admin:
        groups.append({"id": None, "key": "other", "name": "Other phone agents"})
    out = []
    for g in groups:
        cond = SignalItem.chatbot_id.is_(None) if g["id"] is None else SignalItem.chatbot_id == g["id"]
        total = db.scalar(select(func.count(SignalItem.id)).where(cond)) or 0
        recent = db.scalar(select(func.count(SignalItem.id)).where(cond, SignalItem.asked_at >= since)) or 0
        tcond = SignalTopic.chatbot_id.is_(None) if g["id"] is None else SignalTopic.chatbot_id == g["id"]
        open_topics = db.scalar(select(func.count(SignalTopic.id)).where(tcond, SignalTopic.status == "open")) or 0
        out.append({**g, "items": total, "recent": recent, "open_topics": open_topics})
    return {"kbs": out, "enabled": enabled(), "last_run": _state["last_run"], "last_error": _state["last_error"],
            "running": _state["running"], "labels": LABELS}


@router.get("/topics")
def topics(kb: str, status: str = "open", days: int = 30, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The topics of one KB (its key, or "other"), most asked first. status: open | filed | resolved | dismissed | all."""
    if kb == "other":
        if not user.is_admin:
            raise HTTPException(404, "Not found")
        bot_id = None
    else:
        bot = db.scalar(select(Chatbot).where(Chatbot.key == kb))
        if bot is None or allowed_cats(db, user, bot.id) is not None:
            raise HTTPException(404, "Not found")
        bot_id = bot.id
    since = now() - timedelta(days=days) if days > 0 else None
    cond = SignalTopic.chatbot_id.is_(None) if bot_id is None else SignalTopic.chatbot_id == bot_id
    rows = list(db.scalars(select(SignalTopic).where(cond)))
    by_topic: dict[int, list[SignalItem]] = {}
    icond = SignalItem.chatbot_id.is_(None) if bot_id is None else SignalItem.chatbot_id == bot_id
    for i in db.scalars(select(SignalItem).where(icond, SignalItem.topic_id.is_not(None))):
        by_topic.setdefault(i.topic_id, []).append(i)
    out = [topic_dict(db, t, since, by_topic.get(t.id, [])) for t in rows]
    if status != "all":
        out = [t for t in out if t["status"] == status]
    out.sort(key=lambda t: (t["recent"], t["count"], t["last_asked_at"] or ""), reverse=True)
    return {"topics": out}


@router.get("/topics/{tid}")
def topic(tid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    t = _topic(db, user, tid)
    items = list(db.scalars(select(SignalItem).where(SignalItem.topic_id == t.id).order_by(SignalItem.asked_at.desc())))
    return {"topic": topic_dict(db, t, None, items), "items": [item_dict(i) for i in items]}


class FileBody(BaseModel):
    project_id: int
    assignee_id: int | None = None
    priority: str = "medium"
    title: str | None = None


def issue_text(db: Session, t: SignalTopic, items: list[SignalItem]) -> str:
    """The issue's description, in plain lines (Worklog shows descriptions as typed)."""
    bot = db.get(Chatbot, t.chatbot_id) if t.chatbot_id else None
    kinds: dict[str, int] = {}
    for i in items:
        kinds[i.failure_type] = kinds.get(i.failure_type, 0) + 1
    lines = ([t.summary, ""] if t.summary else []) + [
        f"{len(items)} question{'s' if len(items) != 1 else ''} the {bot.name + ' ' if bot else ''}assistants couldn't "
        "answer well, found by Signal from AgentScope's evaluations.",
        "Why: " + ", ".join(f"{LABELS.get(k, k)} ({n})" for k, n in sorted(kinds.items(), key=lambda kv: -kv[1])),
        "", "What people asked:"]
    for i in items[:10]:
        when = i.asked_at.strftime("%b %-d") if i.asked_at else ""
        lines.append(f"- {i.question.strip()[:300]} ({CHANNEL.get(i.source, i.source)}, {when})")
    if len(items) > 10:
        lines.append(f"- and {len(items) - 10} more (Signal topic {t.id})")
    lines += ["", "What the assistant said:", (items[0].answer or "").strip()[:700]]
    best = next((i.suggested_answer for i in items if (i.suggested_answer or "").strip()), "")
    if best:
        lines += ["", "Suggested answer (AI, check the facts before publishing):", best.strip()[:1500]]
    lines += ["", "When the KB has the answer, mark this issue done: Signal then shows the topic as resolved and counts "
              "any questions that still come in."]
    return "\n".join(lines)


@router.post("/topics/{tid}/file")
def file_topic(tid: int, body: FileBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """File the topic as a Worklog issue (a task) in a project the person can edit."""
    if not can_work(user):
        raise HTTPException(403, "Orbit and Worklog are not turned on for your account.")
    t = _topic(db, user, tid)
    if t.status == "filed" and t.issue_id and db.get(WorkIssue, t.issue_id):
        raise HTTPException(409, "This topic is already filed")
    p = core.get_project(db, user, body.project_id, "edit")
    items = list(db.scalars(select(SignalItem).where(SignalItem.topic_id == t.id).order_by(SignalItem.asked_at.desc())))
    bot = db.get(Chatbot, t.chatbot_id) if t.chatbot_id else None
    ctx = core.Ctx(user, origin="app", via="Signal")
    it = core.create_issue(db, ctx, p, (body.title or f"KB gap: {t.title}")[:300], type="task", priority=body.priority,
                           assignee_id=body.assignee_id, description=issue_text(db, t, items),
                           labels=["signal"] + ([bot.key] if bot else []))
    t.status, t.issue_id, t.filed_by, t.filed_at = "filed", it.id, user.name, now()
    db.commit()
    return {"topic": topic_dict(db, t, None, items), "issue": _issue_info(db, it.id)}


class StatusBody(BaseModel):
    status: str
    reason: str = ""


@router.post("/topics/{tid}/status")
def set_status(tid: int, body: StatusBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Dismiss a topic (not something the KB should answer), or open it again."""
    t = _topic(db, user, tid)
    if body.status not in ("open", "dismissed"):
        raise HTTPException(400, "Status must be open or dismissed")
    t.status = body.status
    t.dismissed_by = user.name if body.status == "dismissed" else None
    t.dismissed_reason = body.reason.strip()[:500] if body.status == "dismissed" else ""
    if body.status == "open":
        t.issue_id = None
    db.commit()
    return topic(tid, user, db)


class RenameBody(BaseModel):
    title: str


@router.post("/topics/{tid}/rename")
def rename(tid: int, body: RenameBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    t = _topic(db, user, tid)
    if not body.title.strip():
        raise HTTPException(400, "Give the topic a title")
    t.title, t.named = body.title.strip()[:200], True
    db.commit()
    return topic(tid, user, db)


class MergeBody(BaseModel):
    into: int
    ids: list[int]


@router.post("/topics/merge")
def merge(body: MergeBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Move every question of these topics into one; the emptied topics go."""
    target = _topic(db, user, body.into)
    for tid in body.ids:
        if tid == target.id:
            continue
        t = _topic(db, user, tid)
        if t.chatbot_id != target.chatbot_id:
            raise HTTPException(400, "Only topics of the same KB can be merged")
        for i in db.scalars(select(SignalItem).where(SignalItem.topic_id == t.id)):
            i.topic_id, i.pinned = target.id, True
        db.delete(t)
    db.commit()
    return topic(target.id, user, db)


class MoveBody(BaseModel):
    topic_id: int | None = None      # None: a new topic of its own


@router.post("/items/{iid}/move")
def move_item(iid: int, body: MoveBody, user: User = Depends(current_user), db: Session = Depends(get_db)):
    i = db.get(SignalItem, iid)
    if i is None or not _can_see(db, user, i.chatbot_id):
        raise HTTPException(404, "Not found")
    if body.topic_id is None:
        t = SignalTopic(chatbot_id=i.chatbot_id, title=i.question[:120], status="open", centroid=i.embedding)
        db.add(t)
        db.flush()
    else:
        t = _topic(db, user, body.topic_id)
        if t.chatbot_id != i.chatbot_id:
            raise HTTPException(400, "That topic belongs to another KB")
    i.topic_id, i.pinned = t.id, True
    db.commit()
    return {"topic_id": t.id}


@router.post("/refresh")
def refresh_now(user: User = Depends(current_user)):
    if not user.is_admin:
        raise HTTPException(403, "Admins only")
    if not enabled():
        raise HTTPException(400, "Signal is off: AGENTSCOPE_API_URL and AGENTSCOPE_SERVICE_TOKEN aren't set")
    threading.Thread(target=run_once, name="signal-now", daemon=True).start()
    return {"started": True}


@router.get("/projects")
def projects(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Worklog projects the person can file into, with their people (for the File dialog)."""
    out = []
    for p in db.scalars(select(WorkProject).where(WorkProject.id.in_(core.visible_ids(user)), WorkProject.status != "archived")
                        .order_by(WorkProject.name)):
        if core.allowed(core.role(db, user, p), "edit"):
            out.append({"id": p.id, "key": p.key, "name": p.name,
                        "people": [{"id": uid, "name": name} for uid, name in core.members(db, p)]})
    return {"projects": out}
