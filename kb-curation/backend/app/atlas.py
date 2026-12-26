"""Atlas: the memory behind the map (planning/atlas.md).

A conversation comes in (Claude Code's sync hook, the connector's atlas_save, an import, a paste) and is kept whole.
Then, in the background and only for the part not read yet:

1. read    every character of the new part goes to the AI in order, in pieces, with what is already remembered. It
           returns decisions, tasks, open questions, highlights and milestones, each with the exact words it came from.
           The words are looked up in the thread: found, the item points at that place; not found, it is marked unchecked.
2. index   the thread is cut into passages for the search (keywords and meaning), only from where it grew.
3. place   the thread goes into a project (an existing one, or a new one) and is linked to the threads it continues,
           depends on or relates to. The AI only picks among the projects and threads it was shown.
4. settle  what the thread finished, answered or replaced is closed in the rest of its project.
5. brief   the project's "where it stands / left off / next" is rewritten from all its threads.

Nothing is summarised away: the full text stays, so a long conversation is as exact on day 90 as on day 1.
"""
from __future__ import annotations

import logging
import math
import os
import queue
import re
import threading
import time
from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, defer

from . import ai, db as dbmod, personal as pk
from .atlas_models import (COLORS, ITEM_KINDS, ITEM_STATUS, LINK_KINDS, PROJECT_STATUS, THREAD_STATES, AtlasChunk, AtlasItem, AtlasLink,
                           AtlasProject, AtlasSetting, AtlasThread)
from .models import User, now

log = logging.getLogger(__name__)
TZ = ZoneInfo("America/Chicago")   # Lubbock: the day a conversation happened, as the person saw it
NAME = "Atlas"
AREA = "personal"            # usage records and the model choice: Atlas is part of Personal KB
MAX_THREAD = 4_000_000       # characters kept of one conversation
SEGMENT = 45_000             # characters read by the AI at once
CHUNK, OVERLAP = 1200, 150
WAIT_FOR = 1500              # a session that is still going is read once this much is new


def on(d: datetime | None) -> str:
    """A date as the person saw it."""
    return d.astimezone(TZ).strftime("%b %-d, %Y") if d else ""


# ── keeping a conversation ────────────────────────────────────────────────────

def tidy(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def merge(old: str, new: str) -> str:
    """The conversation after `new` arrives. `new` is the whole conversation again, or its tail (a long session is sent
    from its end), or only what was said since. What is already kept never moves."""
    if not new:
        return old
    if not old or new.startswith(old):
        return new
    if new in old:
        return old
    probe = new[:200]
    p = old.rfind(probe)
    while p >= 0:                                              # `new` starts inside what is kept: join where they agree
        tail = old[p:]
        same = len(os.path.commonprefix([tail, new]))
        if same == len(tail) or same >= 2000:
            return old[:p + same] + new[same:]
        p = old.rfind(probe, 0, p + len(probe) - 1)
    return old + "\n\n" + new


def count_messages(text: str) -> int:
    return len(re.findall(r"(?:^|\n\n)(?:Person|Claude): ", text))


def settings(db: Session, user: User) -> AtlasSetting:
    s = db.get(AtlasSetting, user.id)
    if s is None:
        s = AtlasSetting(user_id=user.id)
        db.add(s)
        db.flush()
    return s


def keep(db: Session, user: User, origin: str, external_id: str, text: str, *, title: str = "", folder: str = "", claude_project: str = "",
         started_at: datetime | None = None, last_at: datetime | None = None, wait: bool = False) -> tuple[AtlasThread, int]:
    """Store what came in. Returns the thread and how many characters are new. `wait`: keep it without reading it (an
    import, until the person picks it)."""
    text = tidy(text)[-MAX_THREAD:]
    t = db.scalar(select(AtlasThread).where(AtlasThread.user_id == user.id, AtlasThread.origin == origin, AtlasThread.external_id == external_id[:200]))
    if t is None:
        t = AtlasThread(user_id=user.id, origin=origin, external_id=external_id[:200], title=title.strip()[:300], folder=folder.strip()[:1000],
                        claude_project=claude_project.strip()[:300], text=text, status="waiting" if wait else "queued", started_at=started_at,
                        last_at=last_at or now(), messages=count_messages(text))
        db.add(t)
        db.flush()
        return t, len(text)
    before = t.text or ""
    after = merge(before, text)[:MAX_THREAD]
    grew = len(after) - len(before)
    if after != before:
        same = len(os.path.commonprefix([before, after]))
        if same < len(before):                                # the end of what was kept was rewritten: read that part again
            t.read_upto = min(t.read_upto, same)
            grew = len(after) - same
        t.text, t.messages, t.last_at, t.updated_at = after, count_messages(after), last_at or now(), now()
    if title.strip() and not t.title:
        t.title = title.strip()[:300]
    if claude_project.strip():
        t.claude_project = claude_project.strip()[:300]
    if folder.strip() and not t.folder:
        t.folder = folder.strip()[:1000]
    t.started_at = t.started_at or started_at
    return t, max(grew, 0)


# ── the background worker ─────────────────────────────────────────────────────

_jobs: "queue.Queue[tuple[str, int]]" = queue.Queue()
_waiting: set[tuple[str, int]] = set()
_lock = threading.Lock()
_started = False


def _put(job: tuple[str, int]) -> None:
    global _started
    with _lock:
        if not _started:
            threading.Thread(target=_worker, name="atlas-read", daemon=True).start()
            _started = True
        if job in _waiting:
            return
        _waiting.add(job)
    _jobs.put(job)


def queue_thread(thread_id: int) -> None:
    _put(("thread", thread_id))


def queue_brief(project_id: int | None) -> None:
    if project_id:
        _put(("brief", project_id))


def _worker() -> None:
    while True:
        job = _jobs.get()
        with _lock:
            _waiting.discard(job)
        try:
            if job[0] == "thread":
                read_thread(job[1])
            else:
                with dbmod.SessionLocal() as db:
                    brief(db, job[1])
                    db.commit()
        except Exception:  # noqa: BLE001 - a thread carries its own error; the worker goes on
            log.exception("Atlas: job %s failed", job)


def unread(db: Session, older_than: timedelta = timedelta(0)) -> list[int]:
    """Threads with text that was never read: interrupted by a restart, or a session that stopped without saying so."""
    return list(db.scalars(select(AtlasThread.id).where(
        AtlasThread.status != "waiting", AtlasThread.updated_at <= now() - older_than,
        or_(AtlasThread.status.in_(("queued", "reading")), (AtlasThread.status == "ready") & (func.length(AtlasThread.text) > AtlasThread.read_upto)))
        .order_by(AtlasThread.id)))


def _sweeper() -> None:
    while True:
        time.sleep(600)
        try:
            with dbmod.SessionLocal() as db:
                due = unread(db, timedelta(minutes=20))
            for tid in due:
                queue_thread(tid)
        except Exception:  # noqa: BLE001 - try again next time
            pass


def start_background() -> None:
    """Queue again whatever a restart interrupted, and from then on pick up sessions that went quiet."""
    with dbmod.SessionLocal() as db:
        stuck = unread(db)
    for tid in stuck:
        queue_thread(tid)
    threading.Thread(target=_sweeper, name="atlas-sweep", daemon=True).start()


# ── 1. read ───────────────────────────────────────────────────────────────────

READ_SYSTEM = """You keep a person's long-term memory of their conversations with Claude, so that nothing important is lost when a
conversation gets long or a new one starts. You get one part of a conversation (parts come in order; the earlier parts were read
before), what is already remembered, and you return what this part adds.

Return JSON only:
{
 "title": "5 to 9 words naming what the conversation is about, in sentence case",
 "summary": "the whole conversation so far in 3 to 6 sentences: the goal, what was done, what was decided, where it stands. Rewrite the earlier summary so it includes this part.",
 "state": "active | blocked | paused | done",
 "topics": ["2 to 6 specific subjects this conversation is really about: a product, feature, system, technology, file or person"],
 "items": [{"kind": "decision | task | question | highlight | milestone",
            "text": "one sentence that stands on its own, specific: names, numbers, files, versions",
            "detail": "the reason or context in one or two sentences, or an empty string",
            "quote": "the words in this part that show it, copied exactly, character for character, 8 to 40 words from a single message"}],
 "updates": [{"id": 0, "status": "done | dropped | answered | superseded", "note": "what happened, one sentence"}]
}

The kinds:
- decision: a choice that was made, and it stays made (what was chosen, over what).
- task: concrete work that is still to do, or a next step that was agreed.
- question: something left open that needs an answer.
- highlight: a fact, finding, constraint, number or lesson worth keeping.
- milestone: something that was finished, shipped, fixed or verified.

Rules:
- Only what the text says. Never guess, never fill a gap, never add your own advice.
- The quote must be in this part exactly as written. If you cannot quote it, leave the item out.
- Do not repeat anything already remembered. When this part changes a remembered item (a task was done or dropped, a
  question was answered, a decision was reversed), put it in "updates" with that item's id, and add no new item for it
  unless a new decision replaced the old one.
- Plans the person rejected are not decisions. Something Claude offered and the person did not take up is not a task.
- A decision is superseded only when it no longer holds as a whole. A detail of it changing (a file extension, a number)
  is a new decision next to it, not a replacement.
- Topics: only what this conversation itself is about. Use a known topic's exact spelling when, and only when, it is the
  same thing; never copy known topics just because they are listed.
- At most 12 items for this part, the most important first. Small talk and tool noise give no items.
- "state": done when the work the conversation was for is finished; blocked when it waits on something; paused when it
  was set aside; otherwise active."""


def segments(text: str, start: int) -> list[tuple[int, int]]:
    """[start, end) pieces of the unread text, each ending where a message ends when one is near."""
    out, i, n = [], start, len(text)
    while i < n:
        end = min(n, i + SEGMENT)
        if end < n:
            cut = max(text.rfind("\n\nPerson: ", i + SEGMENT // 2, end), text.rfind("\n\nClaude: ", i + SEGMENT // 2, end))
            if cut <= i:
                cut = text.rfind("\n\n", i + SEGMENT // 2, end)
            if cut > i:
                end = cut
        out.append((i, end))
        i = end
    return out


_FOLD = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", " ": " "})


def _flat(s: str) -> tuple[str, list[int]]:
    """`s` in lower case with every run of white space as one space, and for each character where it was in `s`."""
    out, where, gap = [], [], True
    for i, ch in enumerate(s.translate(_FOLD)):
        if ch.isspace():
            if not gap:
                out.append(" ")
                where.append(i)
            gap = True
        else:
            out.append(ch.lower())
            where.append(i)
            gap = False
    return "".join(out), where


def locate(part: str, quote: str) -> int | None:
    """Where the quote starts in `part`, when its words are there (white space, case and curly quotes aside)."""
    q = _flat(quote)[0].strip().strip('"').strip()
    if len(q) < 12:
        return None
    flat, where = _flat(part)
    p = flat.find(q)
    if p < 0 and "..." in q:                                   # a quote with a gap: its first run of words
        q = max(q.split("..."), key=len).strip()
        p = flat.find(q) if len(q) >= 24 else -1
    return where[p] if p >= 0 else None


def _remembered(db: Session, t: AtlasThread) -> list[AtlasItem]:
    """What the AI is shown as already known: this thread's items, and what is still open in the rest of its project."""
    own = list(db.scalars(select(AtlasItem).where(AtlasItem.thread_id == t.id).order_by(AtlasItem.id.desc()).limit(80)))
    near = AtlasThread.project_id == t.project_id
    if not t.project_id:                                      # not filed yet: go by the threads that look connected
        near = AtlasThread.id.in_([o.id for o in candidates(db, t, limit=6, floor=0.25)] or [0])
    rest = list(db.scalars(select(AtlasItem).join(AtlasThread, AtlasThread.id == AtlasItem.thread_id)
                           .where(near, AtlasItem.thread_id != t.id, AtlasItem.user_id == t.user_id, AtlasItem.status.in_(("open", "active")))
                           .order_by(AtlasItem.id.desc()).limit(40)))
    return own[::-1] + rest


def known_topics(db: Session, user_id: int, limit: int = 60) -> list[str]:
    seen: Counter = Counter()
    for topics in db.scalars(select(AtlasThread.topics).where(AtlasThread.user_id == user_id)):
        seen.update(str(x) for x in topics or [])
    return [k for k, _ in seen.most_common(limit)]


def _same(a: str, b: str) -> bool:
    return " ".join(pk.words(a)) == " ".join(pk.words(b))


def read_part(db: Session, t: AtlasThread, a: int, b: int) -> None:
    """Read text[a:b] for memory and store what it adds."""
    part = t.text[a:b]
    items = _remembered(db, t)
    known = "\n".join(f"- id {i.id} [{i.kind}{', ' + i.status if i.status else ''}] {i.text}" for i in items) or "(nothing yet)"
    before = t.text[max(0, a - 1500):a]
    msg = (f"Conversation: “{t.title or 'untitled'}”" + (f" · Claude project: {t.claude_project}" if t.claude_project else "")
           + (f" · folder: {t.folder}" if t.folder else "") + (f" · started {on(t.started_at)}" if t.started_at else "")
           + f"\nPart: characters {a:,} to {b:,} of {len(t.text):,}."
           + f"\n\nSummary of the earlier parts:\n{t.summary or '(this is the first part)'}"
           + f"\n\nAlready remembered:\n{known}"
           + f"\n\nKnown topics: {', '.join(known_topics(db, t.user_id)) or '(none yet)'}"
           + (f"\n\nThe end of the earlier part, for context only (do not take items from it):\n<<<\n{before}\n>>>" if before else "")
           + f"\n\nThis part:\n<<<\n{part}\n>>>")
    out = ai.ask_json(READ_SYSTEM, msg, kind="atlas", max_tokens=5000, timeout=240, area=AREA)
    if isinstance(out.get("summary"), str) and out["summary"].strip():
        t.summary = out["summary"].strip()[:4000]
    title = str(out.get("title") or "").strip().strip('"“”')[:300]
    if title and not t.titled_by_person and (t.origin in ("claude_code", "paste") or not t.title or t.title.lower().startswith("untitled")):
        t.title = title
    if out.get("state") in THREAD_STATES:
        t.state = out["state"]
    topics = [str(x).strip()[:60] for x in out.get("topics") or [] if str(x).strip()][:8]
    if topics:
        old = {x.lower(): x for x in t.topics or []}
        for x in topics:
            old.setdefault(x.lower(), x)
        t.topics = list(old.values())[-16:]
    shown = {i.id: i for i in items}
    for u in out.get("updates") or []:
        it = shown.get(u.get("id")) if isinstance(u, dict) else None
        if it is None or it.by_person:                        # never touch an item the AI was not shown, or one the person wrote
            continue
        if u.get("status") in ITEM_STATUS[it.kind] and u["status"] != it.status:
            it.status, it.note, it.updated_at = u["status"], str(u.get("note") or "")[:500], now()
    for raw in (out.get("items") or [])[:12]:
        if not isinstance(raw, dict) or raw.get("kind") not in ITEM_KINDS or not str(raw.get("text") or "").strip():
            continue
        text = str(raw["text"]).strip()[:600]
        if any(i.kind == raw["kind"] and _same(i.text, text) for i in items):
            continue
        quote = str(raw.get("quote") or "").strip()[:800]
        at = locate(part, quote) if quote else None
        it = AtlasItem(user_id=t.user_id, thread_id=t.id, kind=raw["kind"], text=text, detail=str(raw.get("detail") or "").strip()[:800],
                       quote=quote, at=a + at if at is not None else None, verified=at is not None, status=ITEM_STATUS[raw["kind"]][0])
        db.add(it)
        items.append(it)
    t.read_upto = b


# ── 2. index ──────────────────────────────────────────────────────────────────

def split(text: str, start: int = 0) -> list[tuple[int, str]]:
    """(where it starts, passage) from `start` on: about CHUNK characters, ending at a paragraph or sentence when one is
    near, each beginning a little before the last one ended."""
    out, i, n = [], start, len(text)
    while i < n:
        end = min(n, i + CHUNK)
        if end < n:
            cut = max(text.rfind("\n\n", i + CHUNK // 2, end), text.rfind("\n", i + CHUNK * 2 // 3, end), text.rfind(". ", i + CHUNK * 2 // 3, end) + 1)
            if cut > i:
                end = cut
        if text[i:end].strip():
            out.append((i, text[i:end].strip()))
        if end >= n:
            break
        i = max(end - OVERLAP, i + 1)
    return out


def index(db: Session, t: AtlasThread) -> None:
    """Passages for the search. A thread only grows at its end, so everything but its last passage is kept."""
    have = list(db.scalars(select(AtlasChunk).where(AtlasChunk.thread_id == t.id).order_by(AtlasChunk.position)))
    stale = [c for c in have if t.text[c.start:c.start + 40].strip()[:20] != c.text[:20]]       # the text under them was rewritten
    if stale:
        first = min(c.position for c in stale)
        for c in have[first:]:
            db.delete(c)
        have = have[:first]
    start, position = 0, 0
    if have:
        last = have.pop()
        start, position = last.start, last.position
        db.delete(last)
    pieces = split(t.text, start)
    vecs = pk.embed([f"{t.title}\n{p}" for _, p in pieces]) if pieces else None
    for n, (at, p) in enumerate(pieces):
        db.add(AtlasChunk(thread_id=t.id, user_id=t.user_id, position=position + n, start=at, text=p, embedding=vecs[n].tobytes() if vecs else None))


DRIFT_FLOOR = 0.35           # the similarity two unrelated subjects still have here (every passage is embedded under the thread's title)
DRIFT_WORDS = ((0.15, "Stayed on its subject"), (0.35, "Some drift"), (0.6, "Drifted"), (2.0, "Far from where it started"))


def drift(db: Session, t: AtlasThread) -> dict | None:
    """How far a conversation's subject moved from where it began, from the passages' embeddings (no AI call).

    The opening passages are the anchor. Every passage is compared with it; 0 means it reads like the opening, 1 like
    an unrelated subject. Returns the curve along the conversation (smoothed, at most 120 points of [how far through,
    drift]), where it ended, its furthest point, and the places the subject changed sharply. None for a short thread
    or when passages were never embedded."""
    rows = db.execute(select(AtlasChunk.start, AtlasChunk.embedding).where(AtlasChunk.thread_id == t.id, AtlasChunk.embedding.is_not(None))
                      .order_by(AtlasChunk.position)).all()
    if len(rows) < 8:
        return None
    v = np.stack([np.frombuffer(e, dtype=np.float32) for _, e in rows])
    v = v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)
    k = max(2, len(v) // 20)
    anchor = v[:k].mean(0)
    anchor /= max(float(np.linalg.norm(anchor)), 1e-9)
    sim = v @ anchor
    s0 = float(sim[:k].mean())
    d = np.clip((s0 - sim) / max(s0 - DRIFT_FLOOR, 1e-6), 0, 1)
    w = max(3, len(d) // 30)
    smooth = np.convolve(np.pad(d, (w // 2, w - 1 - w // 2), mode="edge"), np.ones(w) / w, mode="valid")
    total = max(len(t.text), 1)
    where = [min(1.0, s / total) for s, _ in rows]
    step = max(1, -(-len(smooth) // 120))
    curve = [[round(where[i], 4), round(float(smooth[i]), 3)] for i in range(0, len(smooth), step)]
    end = float(smooth[-max(3, len(smooth) // 5):].mean())
    top = int(np.argmax(smooth))
    jumps = np.diff(smooth, prepend=smooth[0])               # a sharp rise: the subject changed here
    shifts = [round(where[i], 4) for i in np.argsort(-jumps)[:5] if jumps[i] > 0.12]
    return {"end": round(end, 3), "peak": round(float(smooth[top]), 3), "peak_at": round(where[top], 4), "label": next(w_ for lim, w_ in DRIFT_WORDS if end < lim),
            "curve": curve, "shifts": sorted(shifts), "passages": len(rows)}


def card(db: Session, t: AtlasThread) -> str:
    """A thread in a few lines: what the AI and the search compare threads by."""
    its = db.scalars(select(AtlasItem).where(AtlasItem.thread_id == t.id, AtlasItem.kind.in_(("decision", "task", "milestone")))
                     .order_by(AtlasItem.id.desc()).limit(8)).all()
    return "\n".join(x for x in [t.title, t.summary, ("Topics: " + ", ".join(t.topics)) if t.topics else "",
                                 *[f"{i.kind}: {i.text}" for i in its]] if x)


# ── 3. place ──────────────────────────────────────────────────────────────────

PLACE_SYSTEM = """You file a conversation into a person's map of their work, and connect it to their other conversations.
You get the conversation's card, their projects, and candidate conversations that may be connected.

Return JSON only:
{
 "project": 0,                       // the id of the project it belongs to, from the list; or null
 "new_project": {"name": "2 to 4 words", "summary": "one sentence"},   // or null. Only when no listed project is the same body of work.
 "links": [{"thread": 0, "kind": "continues | related | depends_on | supersedes | duplicates", "why": "one sentence naming the specific thing they share"}]
}

Rules:
- A project is one body of work (a product, a system, a course, a paper). Prefer an existing project when the conversation
  is part of the same work, even a different feature of it. A suggested project is very likely right.
- Work that only uses another project's results (a talk, a report or a proposal about it) is its own project: link the
  conversations instead of filing it there.
- Link only on something concrete: the same feature, bug, file, document or decision; one picks up where the other stopped;
  one changes what the other decided; one needs the other's result. Both being about code, or about the same broad field,
  is not a link. No link is a fine answer.
- continues: this conversation carries on the work of an earlier one. depends_on: it needs the other's result.
  supersedes: it replaces what the other decided or built. duplicates: the same conversation twice. related: otherwise.
- Only ids from the lists. At most 5 links, the strongest first."""


def _unit(v: bytes | None) -> np.ndarray | None:
    if not v:
        return None
    a = np.frombuffer(v, dtype=np.float32)
    n = float(np.linalg.norm(a))
    return a / n if n else None


def candidates(db: Session, t: AtlasThread, limit: int = 14, floor: float = 0.5) -> list[AtlasThread]:
    """Other threads worth showing the AI as possibly connected: closest in meaning, sharing topics, the same folder or
    Claude project, and the latest of the same project."""
    others = list(db.scalars(select(AtlasThread).options(defer(AtlasThread.text)).where(
        AtlasThread.user_id == t.user_id, AtlasThread.id != t.id, AtlasThread.status != "waiting", AtlasThread.summary != "")))
    if not others:
        return []
    score: Counter = Counter()
    mine = _unit(t.embedding)
    if mine is not None:
        for o in others:
            v = _unit(o.embedding)
            if v is not None and v.shape == mine.shape:
                sim = float(v @ mine)
                if sim > 0.3:
                    score[o.id] += sim * 3
    topics = {x.lower() for x in t.topics or []}
    raw = not t.summary                                       # not read yet: compare by how it begins
    words = set(pk.words(f"{t.title} {t.text[:4000]}" if raw else f"{t.title} {t.summary}"))
    for o in others:
        shared = len(topics & {x.lower() for x in o.topics or []})
        if shared:
            score[o.id] += min(shared, 4) * 0.6
        if t.folder and o.folder == t.folder:
            score[o.id] += 0.8
        if t.claude_project and o.claude_project.lower() == t.claude_project.lower():
            score[o.id] += 0.8
        if t.project_id and o.project_id == t.project_id:
            score[o.id] += 0.3
        ow = set(pk.words(f"{o.title} {o.summary}"))
        if words and ow:
            score[o.id] += 1.5 * len(words & ow) / (len(ow) if raw else math.sqrt(len(words) * len(ow)))
    by = {o.id: o for o in others}
    return [by[i] for i, s in score.most_common(limit) if s >= floor]


def hinted(db: Session, t: AtlasThread) -> AtlasProject | None:
    """The project this thread's folder or Claude project already belongs to."""
    keys = {k.lower() for k in (t.claude_project, t.folder) if k}
    if not keys:
        return None
    for p in db.scalars(select(AtlasProject).where(AtlasProject.user_id == t.user_id).order_by(AtlasProject.last_activity_at.desc())):
        if keys & ({a.lower() for a in p.aliases or []} | {p.name.lower()}):
            return p
    return None


def new_project(db: Session, user_id: int, name: str, summary: str = "", by_person: bool = False) -> AtlasProject:
    name = re.sub(r"\s+", " ", name).strip()[:80] or "Untitled project"
    p = db.scalar(select(AtlasProject).where(AtlasProject.user_id == user_id, func.lower(AtlasProject.name) == name.lower()))
    if p is None:
        n = db.scalar(select(func.count()).select_from(AtlasProject).where(AtlasProject.user_id == user_id)) or 0
        p = AtlasProject(user_id=user_id, name=name, summary=summary.strip()[:1000], color=COLORS[n % len(COLORS)], named_by_person=by_person)
        db.add(p)
        db.flush()
    return p


def _learn(p: AtlasProject, t: AtlasThread) -> None:
    """Later threads from the same folder or Claude project go to the same place."""
    have = {a.lower() for a in p.aliases or []}
    p.aliases = [*(p.aliases or []), *[k for k in (t.claude_project, t.folder) if k and k.lower() not in have]][-20:]


def place(db: Session, t: AtlasThread) -> None:
    hint = hinted(db, t)
    cands = candidates(db, t)
    projects = list(db.scalars(select(AtlasProject).where(AtlasProject.user_id == t.user_id).order_by(AtlasProject.last_activity_at.desc()).limit(60)))
    out: dict = {}
    if ai.enabled():
        names = {p.id: p.name for p in projects}
        plist = "\n".join(f"- id {p.id}: {p.name}" + (" (suggested: its folder or Claude project is already here)" if hint and p.id == hint.id else "")
                          + (f" — {p.summary[:240]}" if p.summary else "") for p in projects) or "(none yet)"
        clist = "\n\n".join(f"id {o.id} · “{o.title}” · {on(o.last_at)} · project: {names.get(o.project_id, 'none')}\n{o.summary[:500]}"
                            + (f"\nTopics: {', '.join(o.topics)}" if o.topics else "") for o in cands) or "(none)"
        msg = (f"The conversation (id {t.id}, {on(t.last_at)}"
               + (f", Claude project “{t.claude_project}”" if t.claude_project else "") + (f", folder {t.folder}" if t.folder else "")
               + f"):\n{card(db, t)}\n\nTheir projects:\n{plist}\n\nCandidate conversations:\n{clist}")
        out = ai.ask_json(PLACE_SYSTEM, msg, kind="atlas", max_tokens=1500, timeout=120, area=AREA)
    if not t.placed_by_person:
        by = {p.id: p for p in projects}
        p = by.get(out.get("project")) if isinstance(out.get("project"), int) else None
        fresh = out.get("new_project")
        if p is None and isinstance(fresh, dict) and str(fresh.get("name") or "").strip():
            p = new_project(db, t.user_id, str(fresh["name"]), str(fresh.get("summary") or ""))
        p = p or hint or (db.get(AtlasProject, t.project_id) if t.project_id else None)
        if p is None and not ai.enabled():                    # no AI to name the work: go by where it came from
            name = t.claude_project or (t.folder.rstrip("/").rsplit("/", 1)[-1] if t.folder else "")
            p = new_project(db, t.user_id, name) if name else None
        if p is not None:
            t.project_id = p.id
            _learn(p, t)
    if t.project_id:
        p = db.get(AtlasProject, t.project_id)
        p.last_activity_at = max(p.last_activity_at, t.last_at)
    ok = {o.id: o for o in cands}
    db.execute(delete(AtlasLink).where(AtlasLink.src_id == t.id, AtlasLink.by_person.is_(False)))
    db.flush()
    for ln in (out.get("links") or [])[:5]:
        o = ok.get(ln.get("thread")) if isinstance(ln, dict) else None
        if o is None or ln.get("kind") not in LINK_KINDS:
            continue
        src, dst = t.id, o.id
        if ln["kind"] == "continues" and (t.started_at or t.created_at) < (o.started_at or o.created_at):
            src, dst = dst, src                               # the later one continues the earlier one
        if db.scalar(select(AtlasLink.id).where(or_((AtlasLink.src_id == src) & (AtlasLink.dst_id == dst), (AtlasLink.src_id == dst) & (AtlasLink.dst_id == src)))):
            continue
        db.add(AtlasLink(user_id=t.user_id, src_id=src, dst_id=dst, kind=ln["kind"], why=str(ln.get("why") or "").strip()[:500]))
        db.flush()


# ── settle what earlier conversations left open ───────────────────────────────

SETTLE_SYSTEM = """A person's memory holds things left open by earlier conversations with Claude: tasks to do, questions to answer,
decisions that stand. A newer conversation in the same project has just been read. Say which of the open things it settles.

Return JSON only: {"updates": [{"id": 0, "status": "done | dropped | answered | superseded", "note": "what the newer conversation says, one sentence"}]}

- done: the task was carried out. dropped: it was decided not to do it. answered: the question got its answer.
  superseded: the decision no longer holds as a whole, because the newer conversation decided otherwise.
- Only when the newer conversation clearly says so. A task that was only talked about, planned again or partly done stays open.
  A decision of which only a detail changed still stands. When unsure, leave it: an empty list is a fine answer.
- Only ids from the list."""


def settle(db: Session, t: AtlasThread) -> None:
    """After a thread is read and filed: close the tasks, questions and decisions of its project that it settles."""
    if not t.project_id or not ai.enabled():
        return
    mine = list(db.scalars(select(AtlasItem).where(AtlasItem.thread_id == t.id).order_by(AtlasItem.id)))
    if not mine:
        return
    older = list(db.execute(select(AtlasItem, AtlasThread.title).join(AtlasThread, AtlasThread.id == AtlasItem.thread_id)
                            .where(AtlasThread.project_id == t.project_id, AtlasItem.user_id == t.user_id, AtlasItem.by_person.is_(False),
                                   AtlasItem.status.in_(("open", "active")), AtlasThread.last_at <= t.last_at,
                                   or_(AtlasItem.thread_id != t.id, AtlasItem.kind != "decision")).order_by(AtlasItem.id.desc()).limit(60)).all())
    older = [(i, title) for i, title in older if i.thread_id != t.id or i.status == "open"]
    if not older:
        return
    msg = (f"The newer conversation: “{t.title}” ({on(t.last_at)})\n{t.summary}\nWhat was taken from it:\n"
           + "\n".join(f"- [{i.kind}{', ' + i.status if i.status else ''}] {i.text}" + (f" ({i.detail})" if i.detail else "") for i in mine)
           + "\n\nStill open from this and earlier conversations:\n"
           + "\n".join(f"- id {i.id} [{i.kind}, {i.status}] {i.text} (from “{title}”)" for i, title in older))
    out = ai.ask_json(SETTLE_SYSTEM, msg, kind="atlas", max_tokens=1500, timeout=120, area=AREA)
    shown = {i.id: i for i, _ in older}
    for u in out.get("updates") or []:
        it = shown.get(u.get("id")) if isinstance(u, dict) else None
        if it is not None and u.get("status") in ITEM_STATUS[it.kind] and u["status"] != it.status:
            it.status, it.note, it.updated_at = u["status"], str(u.get("note") or "")[:500], now()


# ── 4. brief ──────────────────────────────────────────────────────────────────

BRIEF_SYSTEM = """You keep the brief of one of a person's projects, from the conversations they had about it with Claude.
You get each conversation's summary (newest first), the decisions made, and what is still open.

Return JSON only:
{
 "summary": "what the project is and where it stands now: what exists, what was decided. 2 to 4 sentences.",
 "left_off": "exactly where the work stopped in the most recent conversation, so they can pick it up days later. 1 to 2 sentences.",
 "next_steps": ["up to 5 concrete next steps, most important first"],
 "status": "active | paused | done"
}
Only what you are given. Where a newer conversation disagrees with an older one, the newer one is right. A next step is
something still open below, not something already done."""


def brief(db: Session, project_id: int) -> None:
    p = db.get(AtlasProject, project_id)
    if p is None:
        return
    threads = list(db.scalars(select(AtlasThread).options(defer(AtlasThread.text)).where(AtlasThread.project_id == p.id, AtlasThread.status == "ready")
                              .order_by(AtlasThread.last_at.desc()).limit(30)))
    if not threads:
        return
    p.last_activity_at = max(t.last_at for t in threads)
    if not ai.enabled():
        p.summary = p.summary or threads[0].summary
        return
    ids = [t.id for t in threads]
    items = list(db.scalars(select(AtlasItem).where(AtlasItem.thread_id.in_(ids)).order_by(AtlasItem.id.desc()).limit(400)))
    pick = lambda kind, status, n: [i for i in items if i.kind == kind and i.status == status][:n]   # noqa: E731
    lines = lambda xs: "\n".join(f"- {i.text}" for i in xs) or "(none)"                                 # noqa: E731
    msg = (f"Project: {p.name}\n\nConversations, newest first:\n"
           + "\n\n".join(f"“{t.title}” · {on(t.last_at)} · {t.state}\n{t.summary}" for t in threads)
           + f"\n\nDecisions that stand:\n{lines(pick('decision', 'active', 25))}"
           + f"\n\nTasks still open:\n{lines(pick('task', 'open', 30))}"
           + f"\n\nQuestions still open:\n{lines(pick('question', 'open', 15))}"
           + f"\n\nRecently finished:\n{lines([i for i in items if i.kind == 'milestone'][:12])}")
    out = ai.ask_json(BRIEF_SYSTEM, msg, kind="atlas", max_tokens=1500, timeout=120, area=AREA)
    if str(out.get("summary") or "").strip():
        p.summary = str(out["summary"]).strip()[:2000]
    p.left_off = str(out.get("left_off") or "").strip()[:1000]
    p.next_steps = [str(x).strip()[:300] for x in out.get("next_steps") or [] if str(x).strip()][:5]
    if out.get("status") in PROJECT_STATUS:
        p.status = out["status"]
    p.updated_at = now()


# ── the whole run for one thread ──────────────────────────────────────────────

def read_thread(thread_id: int, db: Session | None = None) -> None:
    """Read what is new in a thread, index it, place it and bring its project's brief up to date. Each part is saved as
    it is read, so a failure half-way picks up from there."""
    own = db is None
    db = db or dbmod.SessionLocal()
    try:
        t = db.get(AtlasThread, thread_id)
        if t is None or t.status == "waiting":
            return
        was = t.project_id
        t.status, t.error = "reading", ""
        db.commit()
        try:
            if ai.enabled():
                for a, b in segments(t.text, t.read_upto):
                    read_part(db, t, a, b)
                    db.commit()
            index(db, t)
            db.commit()
            t.drift = drift(db, t)
            vec = pk.embed([card(db, t)])
            t.embedding = vec[0].tobytes() if vec else None
            place(db, t)
            db.commit()
            settle(db, t)
            t.status, t.updated_at = "ready", now()
            db.commit()
            for pid in {was, t.project_id} - {None}:
                brief(db, pid)
            db.commit()
        except Exception as e:  # noqa: BLE001 - what was read so far is kept; the thread says what went wrong
            db.rollback()
            t = db.get(AtlasThread, thread_id)
            if t is not None:
                t.status, t.error = "error", (str(e) if isinstance(e, ai.AIError) else f"Reading stopped ({type(e).__name__}: {e}).")[:500]
                db.commit()
            if not isinstance(e, ai.AIError):
                log.exception("Atlas: could not read thread %s", thread_id)
    finally:
        if own:
            db.close()


def reread(db: Session, t: AtlasThread) -> None:
    """Forget what was taken from the thread (what the person wrote or edited stays) and read it again from the start."""
    db.execute(delete(AtlasItem).where(AtlasItem.thread_id == t.id, AtlasItem.by_person.is_(False)))
    t.read_upto, t.summary, t.status, t.error = 0, "", "queued", ""


# ── search and answers ────────────────────────────────────────────────────────

def _bm25(docs: list[list[str]], qw: list[str]) -> list[float]:
    n = len(docs)
    avg = sum(len(d) for d in docs) / n or 1
    df = Counter(w for d in docs for w in set(d))
    out = []
    for d in docs:
        tf = Counter(d)
        out.append(sum(math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5)) * tf[w] * 2.2 / (tf[w] + 1.2 * (0.25 + 0.75 * len(d) / avg)) for w in qw if w in tf))
    return out


def _fuse(ranks: list[list[int]], k: int) -> list[int]:
    score: Counter = Counter()
    for r in ranks:
        for pos, i in enumerate(r):
            score[i] += 1 / (60 + pos)
    return [i for i, _ in score.most_common(k)]


def search(db: Session, user: User, query: str, project_id: int | None = None, thread_id: int | None = None, k: int = 10) -> list[dict]:
    """The passages of the person's threads that best match, by keywords and by meaning. First the threads are ranked by
    their cards, then the passages of the best ones (and any passage holding the query's words)."""
    q = select(AtlasThread).options(defer(AtlasThread.text)).where(AtlasThread.user_id == user.id, AtlasThread.status.in_(("ready", "queued", "reading", "error")))
    if project_id:
        q = q.where(AtlasThread.project_id == project_id)
    if thread_id:
        q = q.where(AtlasThread.id == thread_id)
    threads = list(db.scalars(q))
    qw = pk.words(query)
    if not threads or not qw:
        return []
    qv = pk.embed([query])
    qu = qv[0] / (np.linalg.norm(qv[0]) + 1e-9) if qv else None
    pick = [t.id for t in threads]
    if len(threads) > 12:
        docs = [pk.words(f"{t.title} {t.summary} {' '.join(t.topics or [])}") for t in threads]
        bm = _bm25(docs, qw)
        ranks = [[i for i in sorted(range(len(threads)), key=lambda i: -bm[i]) if bm[i] > 0][:12]]
        if qu is not None:
            sims = [(float(v @ qu) if (v := _unit(t.embedding)) is not None and v.shape == qu.shape else -1) for t in threads]
            ranks.append([i for i in sorted(range(len(threads)), key=lambda i: -sims[i]) if sims[i] > 0.15][:12])
        pick = [threads[i].id for i in _fuse(ranks, 12)]
    all_ids = [t.id for t in threads]
    rare = sorted(set(qw), key=len, reverse=True)[:5]
    hit = select(AtlasChunk.id).where(AtlasChunk.thread_id.in_(all_ids), or_(*[AtlasChunk.text.ilike(f"%{w}%") for w in rare])).limit(300)
    rows = list(db.scalars(select(AtlasChunk).where(or_(AtlasChunk.thread_id.in_(pick), AtlasChunk.id.in_(hit)))))
    if not rows:
        return []
    by = {t.id: t for t in threads}
    bm = _bm25([pk.words(f"{by[c.thread_id].title} {c.text}") for c in rows], qw)
    ranks = [[i for i in sorted(range(len(rows)), key=lambda i: -bm[i]) if bm[i] > 0][:40]]
    if qu is not None:
        have = [i for i, c in enumerate(rows) if c.embedding and len(c.embedding) == qu.shape[0] * 4]
        if have:
            m = np.vstack([np.frombuffer(rows[i].embedding, dtype=np.float32) for i in have])
            sims = (m @ qu) / (np.linalg.norm(m, axis=1) + 1e-9)
            ranks.append([have[j] for j in np.argsort(-sims)[:40] if sims[j] > 0.15])
    names = dict(db.execute(select(AtlasProject.id, AtlasProject.name).where(AtlasProject.user_id == user.id)).all())
    return [{"thread_id": c.thread_id, "title": by[c.thread_id].title, "project": names.get(by[c.thread_id].project_id, ""), "at": c.start,
             "text": c.text, "when": by[c.thread_id].last_at} for c in (rows[i] for i in _fuse(ranks, k))]


def find_items(db: Session, user: User, query: str, project_id: int | None = None, limit: int = 12) -> list[tuple[AtlasItem, AtlasThread]]:
    """Remembered items whose words match the query, best first."""
    qw = set(pk.words(query))
    if not qw:
        return []
    q = (select(AtlasItem, AtlasThread).join(AtlasThread, AtlasThread.id == AtlasItem.thread_id).options(defer(AtlasThread.text))
         .where(AtlasItem.user_id == user.id, AtlasItem.status.notin_(("dropped",))))
    if project_id:
        q = q.where(AtlasThread.project_id == project_id)
    rows = db.execute(q.order_by(AtlasItem.id.desc()).limit(3000)).all()
    scored = []
    for it, t in rows:
        w = set(pk.words(f"{it.text} {it.detail}"))
        s = len(qw & w) / math.sqrt(len(w) or 1)
        if s > 0:
            scored.append((s + (0.2 if it.kind == "decision" else 0), it, t))
    scored.sort(key=lambda x: -x[0])
    return [(it, t) for _, it, t in scored[:limit]]


ASK_SYSTEM = """You answer a person's questions from their own memory of their conversations with Claude: numbered entries that are
either passages of those conversations or things remembered from them (decisions, tasks, open questions, highlights, milestones),
each with the conversation and date it comes from.

- Use only the numbered entries. Cite each fact right after it with its number in square brackets, like [2] or [1][4].
- When entries disagree, the newer conversation is right: say what changed and cite both.
- Say which conversation and when, where that helps ("decided on Dec 12 in “Billing export”").
- If the entries do not answer the question, say so plainly and say what they do cover. Never guess, and never use outside knowledge.
- Be direct. Short paragraphs or a list. No preamble, no closing offer."""


def ask(db: Session, user: User, question: str, project_id: int | None = None, history: list[dict] | None = None) -> dict:
    """An answer from the memory with the places it came from: {answer, cites: [{n, thread_id, title, at, snippet, kind}]}."""
    history = history or []
    last = next((m["content"] for m in reversed(history) if m.get("role") == "user"), "")
    query = f"{last} {question}" if last and len(pk.words(question)) < 4 else question
    entries: list[dict] = []
    for it, t in find_items(db, user, query, project_id, 10):
        entries.append({"thread_id": t.id, "title": t.title, "at": it.at, "kind": it.kind, "when": t.last_at,
                        "snippet": it.text + (f" ({it.status})" if it.status else ""),
                        "body": f"{it.kind.capitalize()}{' (' + it.status + ')' if it.status else ''}: {it.text}" + (f" {it.detail}" if it.detail else "")
                                + (f" In their words: “{it.quote}”" if it.quote and it.verified else "")})
    for p in search(db, user, query, project_id, k=10):
        entries.append({"thread_id": p["thread_id"], "title": p["title"], "at": p["at"], "kind": "passage", "when": p["when"],
                        "snippet": p["text"][:300], "body": p["text"]})
    for n, e in enumerate(entries, 1):
        e["n"] = n
    cite = lambda e: {k: e[k] for k in ("n", "thread_id", "title", "at", "kind", "snippet")}       # noqa: E731
    if not entries:
        return {"answer": "Nothing in your memory matches that yet.", "cites": []}
    if not ai.enabled():
        return {"answer": "The AI is off on this server, so here is what matches best:\n\n" + "\n\n".join(f"[{e['n']}] {e['snippet']}" for e in entries[:6]),
                "cites": [cite(e) for e in entries[:6]]}
    briefs = ""
    if project_id and (p := db.get(AtlasProject, project_id)) and p.user_id == user.id:
        briefs = f"The project “{p.name}”: {p.summary} Left off: {p.left_off}\n\n"
    ctx = "\n\n".join(f"[{e['n']}] From “{e['title']}” ({on(e['when'])}):\n{e['body']}" for e in entries)
    msgs = [*[{"role": m["role"], "content": m["content"]} for m in history[-6:]],
            {"role": "user", "content": f"{briefs}Entries:\n\n{ctx}\n\nQuestion: {question}"}]
    text = ai.ask(ASK_SYSTEM, msgs, kind="atlas", max_tokens=3000, timeout=120, area=AREA)
    used = {int(x) for x in re.findall(r"\[(\d{1,3})\]", text)}
    return {"answer": text, "cites": [cite(e) for e in entries if e["n"] in used]}
