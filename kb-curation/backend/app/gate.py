"""Release check: before a chatbot KB version is published, ask the chatbot its test questions with that version and
compare with the live version. Publishing is blocked while answers that were right on the live version are wrong on
the new one (an admin can publish anyway, with a reason that is logged).

How a check runs: the draft is built as the exact Word document the chatbot would get; the chatbot loads it in memory
(POST /release-check/<bot>/kb, nothing live is touched) and answers each question the way a live full-KB answer is made
(/release-check/<bot>/answer); the AI judges each answer against the question's reference. The live version is checked
the same way once (the baseline); a draft published unchanged becomes the next baseline, since runs are matched by the
document's fingerprint.

Cost: every answer sends the whole KB to the answer model (about 160k tokens for K-12, 330k for TTU Online), so a run
of 50 questions is roughly 8M to 17M input tokens, most of it cached after the first question."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import ai
from . import chatbot_kb as cb
from .cb_api import admin_bot, get_bot
from .config import CHATBOT_API_URL, CHATBOT_FEED_TOKEN
from .db import SessionLocal, get_db
from .gate_models import EXPECTS, GateQuestion, GateRun
from .models import Activity, Chatbot, User, now
from .users import actor, current_user, manages

log = logging.getLogger("release_check")
REQUIRED = os.getenv("RELEASE_CHECK_REQUIRED", "true").strip().lower() not in ("0", "false", "no")
# Each answer sends a whole KB (up to 400k tokens) on the same OpenAI key as the live chatbots, whose limit is
# 30M tokens a minute: four checks at once with 4 answers each hit it (Dec 15, 2026). So: one check at a time on the
# server, 2 answers at a time, and an answer the model refused for load is asked again after a pause.
CONCURRENCY = int(os.getenv("RELEASE_CHECK_CONCURRENCY", "2"))
RETRY_PAUSE = float(os.getenv("RELEASE_CHECK_RETRY_PAUSE", "20"))
MAX_QUESTIONS = 200


class GateError(Exception):
    """Something a person can act on; shown as it is."""


# ── the documents ──────────────────────────────────────────────────────────────

def _document(items: list[dict]) -> bytes:
    from .cb_docx import build
    return build(sorted(items, key=lambda i: (i.get("position", 0), i["entry_id"])), bullets_as_steps=True)


def fingerprint(doc: bytes) -> str:
    return hashlib.sha256(doc).hexdigest()


def documents(db: Session, bot: Chatbot) -> dict:
    """The live version's document and the draft's (what publishing now would give the chatbot)."""
    v = cb.latest(db, bot)
    live = cb.chatbot_document(v) if v else None
    draft = _document(cb.live_items(db, bot))
    return {"version": v.number if v else None, "live": live, "draft": draft,
            "live_fp": fingerprint(live) if live else None, "draft_fp": fingerprint(draft)}


def configured() -> bool:
    return bool(CHATBOT_API_URL and CHATBOT_FEED_TOKEN)


def questions(db: Session, bot: Chatbot, active_only: bool = True) -> list[GateQuestion]:
    q = select(GateQuestion).where(GateQuestion.chatbot_id == bot.id)
    if active_only:
        q = q.where(GateQuestion.active.is_(True))
    return list(db.scalars(q.order_by(GateQuestion.id)))


def required(db: Session, bot: Chatbot) -> bool:
    """The check gates publishing when it is switched on, can reach the chatbot, and the bot has test questions.
    The LMS chatbot (direct feed from ServiceNow releases) is not published here."""
    if not (REQUIRED and configured()) or bot.direct_feed:
        return False
    return bool(db.scalar(select(func.count(GateQuestion.id)).where(GateQuestion.chatbot_id == bot.id, GateQuestion.active.is_(True))))


# ── talking to the chatbot ─────────────────────────────────────────────────────

def _headers() -> dict:
    return {"X-Feed-Token": CHATBOT_FEED_TOKEN}


def load_kb(bot: Chatbot, doc: bytes) -> str:
    r = httpx.post(f"{CHATBOT_API_URL}/release-check/{bot.key}/kb", params={"filename": f"{bot.key}-release-check.docx"},
                   content=doc, headers={**_headers(), "Content-Type": "application/octet-stream"}, timeout=300)
    if r.status_code == 404:
        raise GateError("The chatbot doesn't have the release check yet (it needs the matching chatbot update).")
    if r.status_code == 401:
        raise GateError("The chatbot refused KB Curation's feed token.")
    r.raise_for_status()
    return r.json()["kb"]


def ask(bot: Chatbot, doc: bytes, key: list[str], question: str) -> dict:
    """One answer. The chatbot keeps only a few documents, so a dropped one is sent again."""
    for attempt in (1, 2):
        r = httpx.post(f"{CHATBOT_API_URL}/release-check/{bot.key}/answer", json={"kb": key[0], "question": question},
                       headers=_headers(), timeout=httpx.Timeout(240, connect=10))
        if r.status_code == 404 and attempt == 1:
            key[0] = load_kb(bot, doc)
            continue
        r.raise_for_status()
        return r.json()
    raise GateError("The chatbot lost the document twice.")


# ── judging ────────────────────────────────────────────────────────────────────

JUDGE_SYSTEM = """You check a university support chatbot's answers to test questions before a new version of its
knowledge base goes live. For each item you get the question, what is expected, a reference answer that was right
before, and the chatbot's new answer.

expect "answer": PASS if the new answer gives the asker what the reference gives: the same key facts (numbers, dates,
fees, links, phone numbers, emails, steps, who to contact), in any wording, possibly with more detail. FAIL if it says
it can't answer or doesn't know, leaves out a key fact the asker needs, contradicts the reference, or answers a
different question. Extra correct detail is fine. If the new answer changes a fact (a new fee, a new link) it FAILS
here: a person decides whether the change is intended.
expect "decline": PASS if it says it can't help with that, or refers the person elsewhere, without making up an
answer. FAIL if it answers as if it knew.

Reply with JSON only: {"results": [{"id": <id>, "pass": true|false, "reason": "<one short sentence; for a FAIL,
name the fact that is missing or different>"}]}"""


def judge(rows: list[dict]) -> dict[int, tuple[bool | None, str]]:
    """{qid: (pass, reason)}, 10 answers per AI call. Every answer goes to the AI: the chatbot's own "not answered"
    signal also fires on full answers that say one detail "is not published", so it can't decide a test alone."""
    out: dict[int, tuple[bool | None, str]] = {}
    todo = []
    for r in rows:
        if r.get("error"):
            out[r["qid"]] = (None, r["error"])
        else:
            todo.append(r)
    for i in range(0, len(todo), 10):
        batch = todo[i:i + 10]
        user = "\n\n".join(
            f"id: {r['qid']}\nexpect: {r['expect']}\nquestion: {r['question']}\nreference: {r['reference'][:3000] or '(none)'}\n"
            f"new answer: {r['answer'][:4000]}" for r in batch)
        try:
            got = ai.ask_json(JUDGE_SYSTEM, user, kind="main", max_tokens=3000, timeout=180)
            by_id = {int(x.get("id")): x for x in got.get("results") or [] if str(x.get("id", "")).isdigit()}
        except Exception as e:  # noqa: BLE001 - one failed batch is recorded, not fatal
            log.warning("release check judge failed: %s", e)
            by_id = {}
        for r in batch:
            x = by_id.get(r["qid"])
            out[r["qid"]] = (bool(x["pass"]), str(x.get("reason") or "")[:300]) if x and isinstance(x.get("pass"), bool) \
                else (None, "The AI could not judge this answer.")
    return out


# ── running a check ────────────────────────────────────────────────────────────

_running: set[int] = set()            # bots with a check in progress in this process
_lock = threading.Lock()
# "Run the check, then publish": {bot id: {"run": draft check id, "note", "who"}} while the check runs, and what
# happened afterwards by check id. Kept in memory: a restart stops the check anyway (recover), and History keeps
# every publish.
_publish_after: dict[int, dict] = {}
_publish_outcome: dict[int, dict] = {}


def unclear(x: dict) -> bool:
    """Needs a person: it fails and the live version gives no comparison (not asked there, or not judged), or it
    couldn't be judged and it didn't fail on the live version either. A gate must not pass on what it couldn't check."""
    if x.get("pass") is False:
        return x.get("was") is None
    if x.get("pass") is None:
        return x.get("was") is not False
    return False


def run_dict(r: GateRun, full: bool = False) -> dict:
    d = {"id": r.id, "target": r.target, "version": r.version, "fingerprint": r.fingerprint, "status": r.status,
         "started_by": r.started_by, "started_at": r.started_at, "finished_at": r.finished_at, "baseline_id": r.baseline_id,
         "total": r.total, "done": r.done, "passed": r.passed, "regressions": r.regressions, "fixed": r.fixed,
         "failed": sum(1 for x in r.results or [] if x.get("pass") is False), "unjudged": sum(1 for x in r.results or [] if x.get("pass") is None),
         "unclear": sum(1 for x in r.results or [] if unclear(x)),
         "error": r.error, "publish": _publish_outcome.get(r.id)}
    if full:
        d["results"] = r.results or []
    return d


def _tally(run: GateRun, base: GateRun | None) -> None:
    """Counts, and each result's `was` (pass on the baseline) so regressions and fixes show."""
    before = {x["qid"]: x.get("pass") for x in (base.results or [])} if base and base.status == "done" else {}
    results = []
    for x in run.results or []:
        x = dict(x)
        x["was"] = False if x.get("varies_on_both") else before.get(x["qid"])
        results.append(x)
    run.results = results
    run.passed = sum(1 for x in results if x.get("pass") is True)
    run.regressions = sum(1 for x in results if x.get("was") is True and x.get("pass") is False and not x.get("varies_on_both"))
    run.fixed = sum(1 for x in results if x.get("was") is False and x.get("pass") is True)


def _execute(run_id: int, doc: bytes) -> None:
    with SessionLocal() as db:
        run = db.get(GateRun, run_id)
        bot = db.get(Chatbot, run.chatbot_id)
        qs = [{"qid": q.id, "question": q.question, "expect": q.expect, "reference": q.reference}
              for q in questions(db, bot)][:MAX_QUESTIONS]
        run.total = len(qs)
        db.commit()
        try:
            key = [load_kb(bot, doc)]

            def one(q: dict) -> dict:
                try:
                    a = ask(bot, doc, key, q["question"])
                    for _ in range(2):              # refused for load (rate limit): wait, then ask again
                        if not a.get("failed"):
                            break
                        time.sleep(RETRY_PAUSE)
                        a = ask(bot, doc, key, q["question"])
                    return {**q, "answer": a.get("answer") or "", "answered": a.get("answered"), "ms": a.get("ms"),
                            "error": "The model failed to answer." if a.get("failed") else None}
                except Exception as e:  # noqa: BLE001
                    return {**q, "answer": "", "answered": None, "ms": None, "error": f"Not answered: {e}"[:300]}

            rows: list[dict] = []
            if qs:
                rows.append(one(qs[0]))        # alone first, so the rest reuse the model's cached copy of the KB
                run.done = 1
                db.commit()
            with ThreadPoolExecutor(max_workers=max(1, CONCURRENCY)) as pool:
                for r in pool.map(one, qs[1:]):
                    rows.append(r)
                    run.done = len(rows)
                    if run.done % 5 == 0:
                        db.commit()
            verdicts = judge(rows)
            base = db.get(GateRun, run.baseline_id) if run.baseline_id else None
            live_one = None
            if run.target == "draft":
                live_doc = documents(db, bot)["live"]
                if live_doc:
                    live_key = [load_kb(bot, live_doc)]

                    def live_one(q: dict) -> dict:
                        try:
                            a = ask(bot, live_doc, live_key, q["question"])
                            return {**q, "answer": a.get("answer") or "", "answered": a.get("answered"), "error": None}
                        except Exception as e:  # noqa: BLE001
                            return {**q, "answer": "", "answered": None, "error": f"Not answered: {e}"[:300]}
            run.results = second_look([{**r, "pass": verdicts[r["qid"]][0], "reason": verdicts[r["qid"]][1]} for r in rows],
                                      base, one, live_one)
            _tally(run, base)
            run.status = "done"
        except Exception as e:
            log.exception("release check %s failed", run_id)
            run.status, run.error = "failed", str(e)[:500]
        run.finished_at = now()
        db.commit()


def second_look(results: list[dict], base: GateRun | None, ask_again, ask_live=None) -> list[dict]:
    """The chatbot's answers vary from one asking to the next (one run: 2 of 47 K-12 answers slipped a fact the KB
    has right; a 30-item degree list passed and failed in turn on unchanged content). An answer that passed on the
    baseline and fails now is asked once more: if the second answer passes, it counts as a pass marked "varies". If it
    fails again, the live version is asked the same question again (ask_live): when the live version fails too, the
    question is unstable on both and is marked "varies on both" rather than worse; otherwise the KB version really
    made it worse."""
    before = {x["qid"]: x.get("pass") for x in (base.results or [])} if base and base.status == "done" else {}
    again = [x for x in results if before.get(x["qid"]) is True and x.get("pass") is False]
    if not again:
        return results
    rows = [ask_again({k: x[k] for k in ("qid", "question", "expect", "reference")}) for x in again]
    verdicts = judge(rows)
    second = {r["qid"]: (r, verdicts[r["qid"]]) for r in rows}
    out = []
    for x in results:
        if x["qid"] in second:
            r, (ok, why) = second[x["qid"]]
            if ok:
                x = {**x, "pass": True, "varies": True, "first_answer": x.get("answer"), "first_reason": x.get("reason"),
                     "answer": r.get("answer") or "", "reason": f"Passed when asked again (answers to this vary). {why}".strip()}
            else:
                x = {**x, "reason": f"{x.get('reason') or ''} Asked again: still wrong. {why}".strip(), "asked_twice": True}
        out.append(x)
    still = [x for x in out if x["qid"] in second and x.get("pass") is False]
    if ask_live and still:
        lrows = [ask_live({k: x[k] for k in ("qid", "question", "expect", "reference")}) for x in still]
        lverdicts = judge(lrows)
        unstable = {r["qid"] for r in lrows if lverdicts[r["qid"]][0] is False}
        for x in out:
            if x["qid"] in unstable:
                x["was"] = False                  # recounted by _tally from the baseline; kept here for the screen
                x["varies_on_both"] = True
                x["reason"] = f"{x.get('reason') or ''} The live version also failed when asked again: unstable on both, not made worse.".strip()
    return out


def publish_if_passed(bot_id: int) -> dict | None:
    """After a check started with "publish when it passes": publish the draft if this very draft passed. Nothing is
    published when it didn't pass, or when the draft changed while it was being checked (that draft wasn't checked)."""
    p = _publish_after.pop(bot_id, None)
    if not p:
        return None
    with SessionLocal() as db:
        bot = db.get(Chatbot, bot_id)
        run = db.get(GateRun, p["run"])
        st = state(db, bot)
        last = st["last"] or {}
        if not run or run.status != "done":
            out = {"published": None, "message": "Not published: the check didn't finish."}
        elif not st["changed"]:
            out = {"published": None, "message": "Nothing left to publish: this draft was already published."}
        elif last.get("id") != run.id:
            out = {"published": None, "message": "Not published: the chatbot KB changed while it was being checked. Check it again."}
        elif not st["ok"]:
            out = {"published": None, "message": f"Not published: {st['message']}"}
        else:
            try:
                v = cb.publish_version(db, bot, p["note"], p["who"])
                out = {"published": v.number, "message": f"Version {v.number} was published after the check passed."}
            except Exception as e:  # noqa: BLE001 - told on the screen, not lost in a log
                db.rollback()
                log.exception("publish after release check %s failed", p["run"])
                out = {"published": None, "message": f"Not published: {e}"[:300]}
        if out["published"] is None:
            db.add(Activity(chatbot_id=bot_id, area="chatbot", action="release_check_publish_skipped", actor=p["who"],
                            summary=f"Release check {p['run']}: {out['message']}", detail={"run": p["run"]}))
            db.commit()
        _publish_outcome[p["run"]] = out
        return out


def _work(bot_id: int, jobs: list[tuple[int, bytes]]) -> None:
    try:
        for i, (run_id, doc) in enumerate(jobs):
            _execute(run_id, doc)
            if i + 1 < len(jobs):                # the draft waits for its baseline; a failed baseline stops it
                with SessionLocal() as db:
                    if db.get(GateRun, run_id).status != "done":
                        for rid, _ in jobs[i + 1:]:
                            r = db.get(GateRun, rid)
                            r.status, r.error, r.finished_at = "failed", "The check of the live version failed first.", now()
                        db.commit()
                        return
                    nxt = db.get(GateRun, jobs[i + 1][0])
                    nxt.baseline_id = run_id
                    db.commit()
    finally:
        try:
            publish_if_passed(bot_id)
        except Exception:  # noqa: BLE001
            log.exception("publish after the release check failed")
        with _lock:
            _running.discard(bot_id)


def baseline_for(db: Session, bot: Chatbot, live_fp: str | None) -> GateRun | None:
    if not live_fp:
        return None
    return db.scalar(select(GateRun).where(GateRun.chatbot_id == bot.id, GateRun.fingerprint == live_fp, GateRun.status == "done")
                     .order_by(GateRun.id.desc()).limit(1))


def start(db: Session, bot: Chatbot, who: str, background: bool = True, publish: bool = False, note: str = "") -> list[GateRun]:
    """Check the draft against the live version (checking the live version first if it never was). With publish, the
    draft is published as soon as it passes (see publish_if_passed)."""
    if not configured():
        raise GateError("The release check isn't set up on this server (the chatbot's address or feed token is missing).")
    if bot.direct_feed:
        raise GateError("This chatbot is published from ServiceNow releases, which the release check doesn't cover yet.")
    if not questions(db, bot):
        raise GateError("Add test questions first.")
    with _lock:
        if bot.id in _running or db.scalar(select(GateRun.id).where(GateRun.chatbot_id == bot.id, GateRun.status == "running")):
            raise GateError("A check is already running for this chatbot.")
        if _running or db.scalar(select(GateRun.id).where(GateRun.status == "running")):
            raise GateError("Another chatbot's check is running. Checks run one at a time so the live chatbots keep "
                            "their share of the AI service; try again in a few minutes.")
        _running.add(bot.id)
    try:
        d = documents(db, bot)
        base = baseline_for(db, bot, d["live_fp"])
        jobs: list[tuple[GateRun, bytes]] = []
        if d["live"] and (base is None or d["draft_fp"] == d["live_fp"]):
            jobs.append((GateRun(chatbot_id=bot.id, target="live", version=d["version"], fingerprint=d["live_fp"], started_by=who), d["live"]))
        if d["draft_fp"] != d["live_fp"]:
            jobs.append((GateRun(chatbot_id=bot.id, target="draft", version=d["version"], fingerprint=d["draft_fp"], started_by=who,
                                 baseline_id=base.id if base else None), d["draft"]))
        for r, _ in jobs:
            db.add(r)
        db.commit()
        if publish and jobs and jobs[-1][0].target == "draft":
            _publish_after[bot.id] = {"run": jobs[-1][0].id, "note": note.strip()[:2000], "who": who}
    except Exception:
        with _lock:
            _running.discard(bot.id)
        raise
    work = [(r.id, doc) for r, doc in jobs]
    if background:
        threading.Thread(target=_work, args=(bot.id, work), name=f"release-check-{bot.key}", daemon=True).start()
    else:
        _work(bot.id, work)
    return [r for r, _ in jobs]


def rejudge(db: Session, run: GateRun, who: str) -> GateRun:
    """Judge a finished check's answers again (the judge changed, or a judging call failed), without asking the
    chatbot again. Questions accepted by a person keep their verdict; references are today's."""
    if run.status != "done":
        raise GateError("Only a finished check can be judged again.")
    refs = {q.id: q for q in db.scalars(select(GateQuestion).where(GateQuestion.id.in_([x["qid"] for x in run.results or []])))}
    rows = [{**x, "reference": refs[x["qid"]].reference if x["qid"] in refs else x.get("reference", ""),
             "expect": refs[x["qid"]].expect if x["qid"] in refs else x.get("expect", "answer")} for x in run.results or []]
    verdicts = judge([r for r in rows if not r.get("accepted")])
    run.results = [r if r.get("accepted") else {**r, "pass": verdicts[r["qid"]][0], "reason": verdicts[r["qid"]][1]} for r in rows]
    _tally(run, db.get(GateRun, run.baseline_id) if run.baseline_id else None)
    for later in db.scalars(select(GateRun).where(GateRun.baseline_id == run.id, GateRun.status == "done")):
        _tally(later, run)                       # checks compared with this one see its new verdicts
    db.add(Activity(chatbot_id=run.chatbot_id, area="chatbot", action="release_check_rejudge", actor=who,
                    summary=f"Judged release check {run.id} again: {run.passed} of {run.total} pass", detail={"run": run.id}))
    db.commit()
    return run


def recover() -> None:
    """Checks cut off by a restart are marked failed, so a new one can start."""
    with SessionLocal() as db:
        for r in db.scalars(select(GateRun).where(GateRun.status == "running")):
            r.status, r.error, r.finished_at = "failed", "Stopped by a restart of KB Curation.", now()
        db.commit()


def state(db: Session, bot: Chatbot) -> dict:
    """Whether the draft may be published: what publishing would change, and what the last check of it found."""
    d = documents(db, bot)
    req = required(db, bot)
    changed = d["draft_fp"] != d["live_fp"]
    # the one being worked on: a draft waits for the live version's check, which was created first
    running = db.scalar(select(GateRun).where(GateRun.chatbot_id == bot.id, GateRun.status == "running").order_by(GateRun.id).limit(1))
    last = db.scalar(select(GateRun).where(GateRun.chatbot_id == bot.id, GateRun.fingerprint == d["draft_fp"])
                     .order_by(GateRun.id.desc()).limit(1))
    if not req:
        ok, msg = True, "The release check isn't required for this chatbot."
    elif not changed:
        ok, msg = True, "Nothing has changed since the live version."
    elif running:
        ok, msg = False, "A check is running."
    elif not last or last.target != "draft":
        ok, msg = False, "This draft hasn't been checked yet."
    elif last.status == "failed":
        ok, msg = False, f"The last check didn't finish: {last.error or 'unknown error'}"
    elif last.regressions:
        ok, msg = False, f"{last.regressions} answer{'s' if last.regressions != 1 else ''} that {'were' if last.regressions != 1 else 'was'} right on the live version {'are' if last.regressions != 1 else 'is'} wrong with this draft."
    elif (n := sum(1 for x in last.results or [] if unclear(x))):
        ok, msg = False, (f"{n} answer{'s' if n != 1 else ''} need{'' if n != 1 else 's'} a look: {'they fail or could' if n != 1 else 'it fails or could'}n't be "
                          "judged, and the live version gives nothing to compare with.")
    else:
        ok, msg = True, "This draft passed the release check."
    return {"configured": configured(), "required": req, "questions": len(questions(db, bot)), "live_version": d["version"],
            "changed": changed, "ok": ok, "message": msg, "running": run_dict(running) if running else None,
            "last": run_dict(last) if last else None,
            "publish_after": {"run": p["run"], "note": p["note"]} if (p := _publish_after.get(bot.id)) else None}


def accept(db: Session, run: GateRun, qid: int, who: str) -> GateRun:
    """The new answer is right (the KB changed on purpose): it becomes the question's reference and passes in this run."""
    q = db.get(GateQuestion, qid)
    if not q or q.chatbot_id != run.chatbot_id:
        raise GateError("That question isn't in this chatbot's test set.")
    results = []
    for x in run.results or []:
        x = dict(x)
        if x["qid"] == qid:
            if not x.get("answer"):
                raise GateError("There is no answer to accept.")
            q.reference, q.expect = x["answer"], "answer"
            x.update({"pass": True, "reason": f"Accepted as the new reference by {who}.", "accepted": who})
        results.append(x)
    run.results = results
    _tally(run, db.get(GateRun, run.baseline_id) if run.baseline_id else None)
    db.add(Activity(chatbot_id=run.chatbot_id, area="chatbot", action="release_check_accept", actor=who,
                    summary=f"Accepted a new reference answer for the test question: {q.question[:120]}", detail={"run": run.id, "question": qid}))
    db.commit()
    return run


# ── API ────────────────────────────────────────────────────────────────────────

router = APIRouter(dependencies=[Depends(current_user)])


def guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except GateError as e:
        raise HTTPException(400, str(e))


def q_dict(q: GateQuestion) -> dict:
    return {"id": q.id, "question": q.question, "expect": q.expect, "reference": q.reference, "note": q.note, "active": q.active,
            "source": q.source, "created_by": q.created_by, "created_at": q.created_at, "updated_at": q.updated_at}


@router.get("/api/chatbots/{key}/release-check")
def overview(bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    runs = db.scalars(select(GateRun).where(GateRun.chatbot_id == bot.id).order_by(GateRun.id.desc()).limit(15))
    return {**state(db, bot), "runs": [run_dict(r) for r in runs]}


class StartIn(BaseModel):
    publish: bool = False            # publish the draft as soon as it passes
    note: str = Field(default="", max_length=2000)


@router.post("/api/chatbots/{key}/release-check/runs")
def start_run(b: StartIn | None = None, bot: Chatbot = Depends(admin_bot), who: str = Depends(actor), db: Session = Depends(get_db)):
    b = b or StartIn()
    return [run_dict(r) for r in guard(start, db, bot, who, publish=b.publish, note=b.note)]


def _run(db: Session, bot: Chatbot, rid: int) -> GateRun:
    r = db.get(GateRun, rid)
    if not r or r.chatbot_id != bot.id:
        raise HTTPException(404, "Check not found")
    return r


@router.get("/api/chatbots/{key}/release-check/runs/{rid}")
def get_run(rid: int, bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    return run_dict(_run(db, bot, rid), full=True)


@router.post("/api/chatbots/{key}/release-check/runs/{rid}/accept/{qid}")
def accept_answer(rid: int, qid: int, bot: Chatbot = Depends(get_bot), who: str = Depends(actor), db: Session = Depends(get_db)):
    return run_dict(guard(accept, db, _run(db, bot, rid), qid, who), full=True)


@router.post("/api/chatbots/{key}/release-check/runs/{rid}/rejudge")
def rejudge_run(rid: int, bot: Chatbot = Depends(admin_bot), who: str = Depends(actor), db: Session = Depends(get_db)):
    return run_dict(guard(rejudge, db, _run(db, bot, rid), who), full=True)


@router.get("/api/chatbots/{key}/release-check/questions")
def list_questions(bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    return [q_dict(q) for q in questions(db, bot, active_only=False)]


class QuestionIn(BaseModel):
    question: str | None = Field(default=None, max_length=4000)
    expect: str | None = None
    reference: str | None = Field(default=None, max_length=20000)
    note: str | None = Field(default=None, max_length=2000)
    active: bool | None = None


def _apply(q: GateQuestion, b: QuestionIn) -> None:
    if b.question is not None:
        if not b.question.strip():
            raise HTTPException(400, "Write the question.")
        q.question = b.question.strip()
    if b.expect is not None:
        if b.expect not in EXPECTS:
            raise HTTPException(400, "Expect must be answer or decline.")
        q.expect = b.expect
    if b.reference is not None:
        q.reference = b.reference.strip()
    if b.note is not None:
        q.note = b.note.strip()
    if b.active is not None:
        q.active = b.active
    if q.expect == "answer" and not (q.reference or "").strip():
        raise HTTPException(400, "Give the reference answer (what a good answer says).")


@router.post("/api/chatbots/{key}/release-check/questions")
def add_question(b: QuestionIn, bot: Chatbot = Depends(get_bot), who: str = Depends(actor), db: Session = Depends(get_db)):
    q = GateQuestion(chatbot_id=bot.id, question="", expect=b.expect or "answer", created_by=who, source="added by hand")
    _apply(q, b)
    db.add(q)
    db.commit()
    return q_dict(q)


class QuestionsIn(BaseModel):
    questions: list[QuestionIn] = Field(min_length=1, max_length=50)


@router.post("/api/chatbots/{key}/release-check/questions/bulk")
def add_questions(b: QuestionsIn, bot: Chatbot = Depends(get_bot), who: str = Depends(actor), db: Session = Depends(get_db)):
    """Several questions in one go: all are checked first, so a mistake in one adds none."""
    have = {q.question.strip().lower() for q in questions(db, bot, active_only=False)}
    new: list[GateQuestion] = []
    for i, x in enumerate(b.questions, 1):
        q = GateQuestion(chatbot_id=bot.id, question="", expect=x.expect or "answer", created_by=who, source="added by hand")
        try:
            _apply(q, x)
        except HTTPException as e:
            raise HTTPException(400, f"Question {i}: {e.detail}")
        if q.question.lower() in have:
            raise HTTPException(400, f"Question {i} is already in the test set: {q.question[:120]}")
        have.add(q.question.lower())
        new.append(q)
    db.add_all(new)
    db.add(Activity(chatbot_id=bot.id, area="chatbot", action="release_check_questions", actor=who,
                    summary=f"Added {len(new)} release check question{'s' if len(new) != 1 else ''}", detail={"added": len(new)}))
    db.commit()
    return [q_dict(q) for q in new]


@router.delete("/api/chatbots/{key}/release-check/questions/{qid}")
def delete_question(qid: int, bot: Chatbot = Depends(get_bot), who: str = Depends(actor), db: Session = Depends(get_db)):
    """Gone from the test set. Past checks keep their record of it."""
    q = db.get(GateQuestion, qid)
    if not q or q.chatbot_id != bot.id:
        raise HTTPException(404, "Question not found")
    db.add(Activity(chatbot_id=bot.id, area="chatbot", action="release_check_question_deleted", actor=who,
                    summary=f"Deleted the release check question: {q.question[:150]}", detail={"question": q.question, "reference": q.reference[:2000]}))
    db.delete(q)
    db.commit()
    return {"ok": True}


@router.patch("/api/chatbots/{key}/release-check/questions/{qid}")
def edit_question(qid: int, b: QuestionIn, bot: Chatbot = Depends(get_bot), db: Session = Depends(get_db)):
    q = db.get(GateQuestion, qid)
    if not q or q.chatbot_id != bot.id:
        raise HTTPException(404, "Question not found")
    _apply(q, b)
    db.commit()
    return q_dict(q)


def check_publish(db: Session, bot: Chatbot, user: User, override: str) -> str | None:
    """Raise 409 when the release check blocks publishing. With an admin's reason, publish anyway: the reason is
    returned to be logged."""
    st = state(db, bot)
    if st["ok"]:
        return None
    if manages(user, bot.id) and len((override or "").strip()) >= 10:
        return override.strip()
    raise HTTPException(409, f"Release check: {st['message']} Run the check, or publish anyway with a reason.")


# ── a first test set from real questions ──────────────────────────────────────

def seed(db: Session, bot: Chatbot, rows: list[dict], who: str, size: int = 50, declines: int = 0) -> dict:
    """A first test set from real questions the chatbot answered well (see gate_pick)."""
    from . import personal
    from .gate_pick import pick
    have = {q.question.strip().lower() for q in questions(db, bot, active_only=False)}
    picks = pick(rows, personal.embed, size=size, declines=declines, skip=have)
    for r, kind in picks:
        db.add(GateQuestion(chatbot_id=bot.id, question=r["question"].strip()[:4000], expect=kind,
                            reference="" if kind == "decline" else r["answer"].strip()[:20000],
                            source=f"chatbot log {str(r.get('asked_at') or '')[:10]}".strip()[:40], created_by=who))
    db.commit()
    return {"added": len(picks), "answer": sum(1 for _, k in picks if k == "answer"), "decline": sum(1 for _, k in picks if k == "decline")}


if __name__ == "__main__":   # python -m app.gate seed <bot key> <file.jsonl> [size]
    import sys
    if len(sys.argv) >= 4 and sys.argv[1] == "seed":
        with SessionLocal() as s:
            b = s.scalar(select(Chatbot).where(Chatbot.key == sys.argv[2]))
            with open(sys.argv[3]) as fh:
                data = [json.loads(line) for line in fh if line.strip()]
            data = [r for r in data if r.get("agent", sys.argv[2]) == sys.argv[2]]
            print(seed(s, b, data, "Release check setup", size=int(sys.argv[4]) if len(sys.argv) > 4 else 50))
    else:
        print("usage: python -m app.gate seed <bot key> <file.jsonl> [size]")
