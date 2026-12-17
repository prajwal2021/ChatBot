"""Release check: test questions answered with the draft and the live chatbot KB, judged, compared; publishing waits
for a passing check unless an admin gives a reason."""
from __future__ import annotations

import re
from io import BytesIO

import pytest
from conftest import needs_db
from test_chatbot_kb import _publish_change, kb  # noqa: F401  (the fixture)

pytestmark = needs_db


@pytest.fixture()
def gate(kb, monkeypatch):  # noqa: F811
    from docx import Document

    from app import ai
    from app import gate as g

    monkeypatch.setattr(g, "configured", lambda: True)
    monkeypatch.setattr(g, "REQUIRED", True)
    calls = {"loads": 0, "asks": 0}

    def load_kb(bot, doc):
        calls["loads"] += 1
        return g.fingerprint(doc)

    def ask(bot, doc, key, question):
        calls["asks"] += 1
        text = " ".join(p.text for p in Document(BytesIO(doc)).paragraphs)
        days = re.search(r"No refunds after (\d+) days", text)
        if "refund" in question.lower() and days:
            return {"answer": f"Refunds can't be made after {days.group(1)} days.", "answered": True, "ms": 5}
        return {"answer": "The available information does not specify that.", "answered": False, "ms": 5}

    def judge_ai(system, user, **kw):
        out = []
        for block in user.split("\n\n"):
            qid = int(re.search(r"id: (\d+)", block).group(1))
            ref = re.search(r"reference: (.*)", block).group(1)
            new = re.search(r"new answer: (.*)", block).group(1)
            out.append({"id": qid, "pass": set(re.findall(r"\d+", ref)) <= set(re.findall(r"\d+", new)), "reason": "facts compared"})
        return {"results": out}

    monkeypatch.setattr(g, "load_kb", load_kb)
    monkeypatch.setattr(g, "ask", ask)
    monkeypatch.setattr(ai, "ask_json", judge_ai)
    return g, calls


def _client(env):
    from fastapi.testclient import TestClient

    from app.db import get_db
    from app.main import app
    from app.models import User
    from app.users import current_user

    app.dependency_overrides[get_db] = lambda: env[0]
    app.dependency_overrides[current_user] = lambda: User(id=1, name="Admin", password_hash="x", is_admin=True)
    return TestClient(app), app


def test_check_blocks_a_worse_draft_until_accepted(kb, gate, env):  # noqa: F811
    g, _ = gate
    s, bot, cb = kb["s"], kb["bot"], kb["cb"]
    from app.models import Activity, CbEntry

    with pytest.raises(g.GateError, match="test questions"):
        g.start(s, bot, "Admin", background=False)
    cb.publish_version(s, bot, "v1", "Pat")
    c, app = _client(env)
    base = "/api/chatbots/k12/release-check"
    try:
        r = c.post(f"{base}/questions", json={"question": "How late can I get a refund?", "reference": "No refunds after 30 days."})
        assert r.status_code == 200
        assert c.post(f"{base}/questions", json={"question": "What's the weather on campus?", "expect": "decline"}).status_code == 200
        assert c.post(f"{base}/questions", json={"question": "No reference given"}).status_code == 400
        assert c.get(base).json()["ok"] is True                       # nothing changed since v1

        _publish_change(kb, kb["art"], "Refund Policy", kb["art"].content.replace("30 days", "14 days"))
        cb.approve(s, s.query(CbEntry).filter_by(sn_article_id=kb["art"].id).one(), "Sam")
        st = c.get(base).json()
        assert (st["ok"], st["changed"], st["message"]) == (False, True, "This draft hasn't been checked yet.")
        assert c.post("/api/chatbots/k12/chatbot/publish", json={"note": "v2"}).status_code == 409

        live, draft = g.start(s, bot, "Admin", background=False)    # the live version first: it is the baseline
        s.expire_all()
        assert (live.target, live.status, live.passed, live.total) == ("live", "done", 2, 2)
        assert (draft.target, draft.status, draft.baseline_id, draft.regressions) == ("draft", "done", live.id, 1)
        st = c.get(base).json()
        assert st["ok"] is False and "1 answer that was right" in st["message"]

        # the change was intended: its new answer becomes the reference, and the draft passes
        bad = next(x for x in draft.results if x["pass"] is False)
        r = c.post(f"{base}/runs/{draft.id}/accept/{bad['qid']}").json()
        assert r["regressions"] == 0
        assert c.get(base).json()["ok"] is True
        assert c.post("/api/chatbots/k12/chatbot/publish", json={"note": "v2"}).json()["number"] == 2

        # the published draft is the next baseline: a later check runs only the new draft
        _publish_change(kb, kb["art"], "Refund Policy", kb["art"].content.replace("14 days", "7 days"))
        cb.approve(s, s.query(CbEntry).filter_by(sn_article_id=kb["art"].id).one(), "Sam")
        runs = g.start(s, bot, "Admin", background=False)
        assert [r.target for r in runs] == ["draft"] and runs[0].baseline_id == draft.id
        s.expire_all()
        assert (runs[0].status, runs[0].regressions) == ("done", 1)                 # 14 → 7 days: wrong against the accepted answer

        # an admin can publish anyway, with a reason that is logged
        assert c.post("/api/chatbots/k12/chatbot/publish", json={"note": "v3", "override": "short"}).status_code == 409
        r = c.post("/api/chatbots/k12/chatbot/publish", json={"note": "v3", "override": "Refund deadline changed by policy"})
        assert r.status_code == 200
        assert s.query(Activity).filter_by(action="published_unchecked").count() == 1
    finally:
        app.dependency_overrides.clear()


def test_not_required_without_questions_or_setup(kb, gate, env, monkeypatch):  # noqa: F811
    g, _ = gate
    s, bot = kb["s"], kb["bot"]
    assert g.required(s, bot) is False                                 # no test questions yet
    monkeypatch.setattr(g, "configured", lambda: False)
    with pytest.raises(g.GateError, match="isn't set up"):
        g.start(s, bot, "Admin", background=False)


def test_every_answer_goes_to_the_judge(gate, monkeypatch):
    from app import ai
    g, _ = gate
    seen = []

    def judge_ai(system, user, **kw):
        ids = [int(x) for x in __import__("re").findall(r"id: (\d+)", user)]
        seen.extend(ids)
        return {"results": [{"id": i, "pass": True, "reason": "complete"} for i in ids]}

    monkeypatch.setattr(ai, "ask_json", judge_ai)
    got = g.judge([
        # the chatbot's "not answered" signal fires on a full answer that says one detail isn't published
        {"qid": 1, "expect": "answer", "answered": False, "question": "q", "reference": "r", "answer": "Log in to Focus... the date is not published."},
        {"qid": 2, "expect": "decline", "answered": False, "question": "q", "reference": "", "answer": "Can't help"},
        {"qid": 3, "expect": "answer", "answered": None, "question": "q", "reference": "r", "answer": "", "error": "Not answered: timeout"},
    ])
    assert seen == [1, 2]
    assert got == {1: (True, "complete"), 2: (True, "complete"), 3: (None, "Not answered: timeout")}


def test_rejudge_uses_saved_answers(kb, gate, env, monkeypatch):  # noqa: F811
    from app import ai
    g, calls = gate
    s, bot, cb = kb["s"], kb["bot"], kb["cb"]
    from app.gate_models import GateQuestion
    cb.publish_version(s, bot, "v1", "Pat")
    s.add(GateQuestion(chatbot_id=bot.id, question="How late can I get a refund?", reference="No refunds after 30 days."))
    s.commit()
    monkeypatch.setattr(ai, "ask_json", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("judge down")))
    (live,) = g.start(s, bot, "Admin", background=False)
    s.expire_all()
    assert (live.status, live.passed, g.run_dict(live)["unjudged"]) == ("done", 0, 1)
    asked = calls["asks"]
    monkeypatch.setattr(ai, "ask_json", lambda system, user, **k: {"results": [{"id": int(__import__("re").search(r"id: (\d+)", user).group(1)), "pass": True, "reason": "ok"}]})
    g.rejudge(s, live, "Admin")
    assert (live.passed, calls["asks"]) == (1, asked)            # judged again, the chatbot not asked again


def test_seed_picks_common_subjects_and_declines(kb, monkeypatch):  # noqa: F811
    import numpy as np

    from app import gate as g
    from app import personal

    s, bot = kb["s"], kb["bot"]
    monkeypatch.setattr(personal, "embed", lambda texts: [np.array([("refund" in t.lower()) * 1.0, ("parking" in t.lower()) * 1.0, 0.1]) for t in texts])
    rows = [{"question": "How do refunds work here?", "answer": "Refunds within 30 days.", "answered": True, "ok": True, "asked_at": "2026-12-01"},
            {"question": "When will my refund arrive?", "answer": "Within 30 days.", "answered": True, "ok": True, "asked_at": "2026-12-03"},
            {"question": "Where is parking on campus?", "answer": "Lot C.", "answered": True, "ok": True, "asked_at": "2026-12-02"},
            {"question": "What is the weather today?", "answer": "I can't help with that.", "answered": False, "ok": True, "asked_at": "2026-12-02"},
            {"question": "Bad answer one here", "answer": "x", "answered": True, "ok": False, "asked_at": "2026-12-02"}]
    got = g.seed(s, bot, rows, "Setup", size=3, declines=1)
    assert got == {"added": 3, "answer": 2, "decline": 1}
    qs = {q.question: (q.expect, q.reference) for q in g.questions(s, bot)}
    assert qs["When will my refund arrive?"] == ("answer", "Within 30 days.")       # the newest of the biggest subject
    assert qs["What is the weather today?"] == ("decline", "")
    assert "Bad answer one here" not in qs


def test_what_could_not_be_checked_blocks(gate):
    g, _ = gate
    assert [g.unclear(x) for x in (
        {"pass": False, "was": True}, {"pass": False, "was": False}, {"pass": False, "was": None},
        {"pass": None, "was": True}, {"pass": None, "was": None}, {"pass": None, "was": False}, {"pass": True, "was": None},
    )] == [False, False, True, True, True, False, False]


def test_seed_skips_personal_details():
    from app.gate_pick import pick
    rows = [{"question": f"Please email me at {e}", "answer": "ok", "answered": True, "ok": True} for e in ("pat@ttu.edu",)]
    rows += [{"question": "My student ID is R11223344 what now", "answer": "ok", "answered": True, "ok": True},
             {"question": "Call me at 806-555-1234 about refunds", "answer": "ok", "answered": True, "ok": True},
             {"question": "How do refunds work here?", "answer": "ok", "answered": True, "ok": True}]
    assert [r["question"] for r, _ in pick(rows, lambda t: None, size=5, declines=0)] == ["How do refunds work here?"]


def test_second_look_at_answers_that_got_worse(gate, monkeypatch):
    from app import ai
    g, _ = gate
    from app.gate_models import GateRun
    base = GateRun(status="done", results=[{"qid": 1, "pass": True}, {"qid": 2, "pass": True}, {"qid": 3, "pass": False}])
    results = [{"qid": 1, "question": "a", "expect": "answer", "reference": "r", "answer": "bad", "pass": False, "reason": "slip"},
               {"qid": 2, "question": "b", "expect": "answer", "reference": "r", "answer": "bad", "pass": False, "reason": "wrong"},
               {"qid": 3, "question": "c", "expect": "answer", "reference": "r", "answer": "bad", "pass": False, "reason": "was wrong"}]
    asked = []
    monkeypatch.setattr(ai, "ask_json", lambda system, user, **k: {"results": [
        {"id": int(i), "pass": i == "1", "reason": "ok" if i == "1" else "no"} for i in __import__("re").findall(r"id: (\d+)", user)]})
    out = g.second_look(results, base, lambda q: (asked.append(q["qid"]) or {**q, "answer": "good", "answered": True}))
    assert asked == [1, 2]                                    # only what got worse is asked again
    by = {x["qid"]: x for x in out}
    assert by[1]["pass"] is True and by[1]["varies"] and by[1]["first_answer"] == "bad"
    assert by[2]["pass"] is False and by[2]["asked_twice"]
    assert by[3]["pass"] is False and "asked_twice" not in by[3]


def test_one_check_at_a_time_across_bots(kb, gate, env):  # noqa: F811
    g, _ = gate
    s, bot, cb = kb["s"], kb["bot"], kb["cb"]
    from app.gate_models import GateQuestion, GateRun
    from app.models import Chatbot
    cb.publish_version(s, bot, "v1", "Pat")
    s.add(GateQuestion(chatbot_id=bot.id, question="How late can I get a refund?", reference="No refunds after 30 days."))
    other = Chatbot(key="other-bot", name="Other", description="")
    s.add(other)
    s.commit()
    s.add(GateRun(chatbot_id=other.id, target="live", fingerprint="x", status="running"))
    s.commit()
    with pytest.raises(g.GateError, match="one at a time"):
        g.start(s, bot, "Admin", background=False)


def test_an_answer_refused_for_load_is_asked_again(kb, gate, env, monkeypatch):  # noqa: F811
    g, calls = gate
    s, bot, cb = kb["s"], kb["bot"], kb["cb"]
    from app.gate_models import GateQuestion
    cb.publish_version(s, bot, "v1", "Pat")
    s.add(GateQuestion(chatbot_id=bot.id, question="How late can I get a refund?", reference="No refunds after 30 days."))
    s.commit()
    monkeypatch.setattr(g, "RETRY_PAUSE", 0)
    real, n = g.ask, {"i": 0}

    def flaky(bot_, doc, key, question):
        n["i"] += 1
        return {"answer": "", "failed": True} if n["i"] == 1 else real(bot_, doc, key, question)
    monkeypatch.setattr(g, "ask", flaky)
    (live,) = g.start(s, bot, "Admin", background=False)
    s.expire_all()
    assert live.results[0]["error"] is None and live.passed == 1 and n["i"] == 2


def test_unstable_on_both_is_not_worse(gate, monkeypatch):
    from app import ai
    g, _ = gate
    from app.gate_models import GateRun
    base = GateRun(status="done", results=[{"qid": 1, "pass": True}, {"qid": 2, "pass": True}])
    results = [{"qid": i, "question": q, "expect": "answer", "reference": "r", "answer": "bad", "pass": False, "reason": "x"}
               for i, q in ((1, "long list"), (2, "fee"))]
    monkeypatch.setattr(ai, "ask_json", lambda system, user, **k: {"results": [
        {"id": int(i), "pass": False, "reason": "no"} for i in __import__("re").findall(r"id: (\d+)", user)]})
    asked_live = []
    out = g.second_look(results, base, lambda q: {**q, "answer": "bad again"},
                        lambda q: (asked_live.append(q["qid"]) or {**q, "answer": "live bad" if q["qid"] == 1 else "live good"}))
    # the judge stand-in fails every answer: both live re-asks fail, so both are unstable rather than worse
    assert asked_live == [1, 2]
    run = GateRun(status="done", results=out, baseline_id=None)
    g._tally(run, base)
    assert run.regressions == 0 and all(x.get("varies_on_both") for x in run.results)


def test_check_then_publish_when_it_passes(kb, gate, env, monkeypatch):  # noqa: F811
    """Release check first: a check started with publish publishes the draft once it passes, and only then."""
    g, _ = gate
    s, bot, cb = kb["s"], kb["bot"], kb["cb"]
    from app.models import Activity, CbEntry, CbVersion

    cb.publish_version(s, bot, "v1", "Pat")
    c, app = _client(env)
    base = "/api/chatbots/k12/release-check"
    try:
        assert c.post(f"{base}/questions", json={"question": "How late can I get a refund?", "reference": "No refunds after 30 days."}).status_code == 200
        # a change that keeps the answer right: the check passes and publishes version 2 with the note
        _publish_change(kb, kb["art"], "Refund Policy", kb["art"].content + " Refunds go back to the card used.")
        cb.approve(s, s.query(CbEntry).filter_by(sn_article_id=kb["art"].id).one(), "Sam")
        runs = g.start(s, bot, "Admin", background=False, publish=True, note="Card refunds")
        s.expire_all()
        draft = runs[-1]
        assert (draft.target, draft.status, draft.regressions) == ("draft", "done", 0)
        v = s.query(CbVersion).filter_by(chatbot_id=bot.id).order_by(CbVersion.number.desc()).first()
        assert (v.number, v.note, v.created_by) == (2, "Card refunds", "Admin")
        st = c.get(base).json()
        assert st["changed"] is False and st["publish_after"] is None
        assert st["last"]["publish"] == {"published": 2, "message": "Version 2 was published after the check passed."}

        # a change that makes an answer worse: checked, not published, and said why
        _publish_change(kb, kb["art"], "Refund Policy", kb["art"].content.replace("30 days", "14 days"))
        cb.approve(s, s.query(CbEntry).filter_by(sn_article_id=kb["art"].id).one(), "Sam")
        r = c.post(f"{base}/runs", json={"publish": True, "note": "14 days"})
        assert r.status_code == 200
        import time
        for _ in range(100):                                   # the API runs it in the background
            st = c.get(base).json()
            if not st["running"] and st["last"] and st["last"].get("publish"):
                break
            time.sleep(0.05)
        assert st["changed"] is True and st["ok"] is False
        assert st["last"]["publish"]["published"] is None and "Not published" in st["last"]["publish"]["message"]
        assert s.query(CbVersion).filter_by(chatbot_id=bot.id).count() == 2
        assert s.query(Activity).filter_by(action="release_check_publish_skipped").count() == 1
        # a plain check (no publish) is still started with no body at all
        seen = {}
        monkeypatch.setattr(g, "start", lambda db, b, who, **kw: seen.update(kw) or [])
        assert c.post(f"{base}/runs").status_code == 200 and seen == {"publish": False, "note": ""}
    finally:
        app.dependency_overrides.clear()


def test_publish_after_skips_a_draft_that_changed_during_the_check(kb, gate, env, monkeypatch):  # noqa: F811
    g, _ = gate
    s, bot, cb = kb["s"], kb["bot"], kb["cb"]
    from app.gate_models import GateQuestion
    from app.models import CbEntry, CbVersion

    cb.publish_version(s, bot, "v1", "Pat")
    s.add(GateQuestion(chatbot_id=bot.id, question="How late can I get a refund?", reference="No refunds after 30 days."))
    s.commit()
    _publish_change(kb, kb["art"], "Refund Policy", kb["art"].content + " Refunds go back to the card used.")
    cb.approve(s, s.query(CbEntry).filter_by(sn_article_id=kb["art"].id).one(), "Sam")
    real = g.publish_if_passed

    def edit_then_publish(bot_id):
        _publish_change(kb, kb["art"], "Refund Policy", kb["art"].content + " Allow 10 days.")    # edited while checking
        cb.approve(s, s.query(CbEntry).filter_by(sn_article_id=kb["art"].id).one(), "Sam")
        return real(bot_id)

    monkeypatch.setattr(g, "publish_if_passed", edit_then_publish)
    runs = g.start(s, bot, "Admin", background=False, publish=True)
    assert "changed while it was being checked" in g._publish_outcome[runs[-1].id]["message"]
    assert s.query(CbVersion).filter_by(chatbot_id=bot.id).count() == 1


def test_add_several_questions_and_delete(kb, env):  # noqa: F811
    from app.gate_models import GateQuestion
    from app.models import Activity
    c, app = _client(env)
    base = "/api/chatbots/k12/release-check/questions"
    s = kb["s"]
    try:
        # one bad row: nothing is added, and the row is named
        r = c.post(f"{base}/bulk", json={"questions": [{"question": "When do classes start?", "reference": "August 25."},
                                                        {"question": "Where is the gym?"}]})
        assert r.status_code == 400 and r.json()["detail"].startswith("Question 2:")
        assert s.query(GateQuestion).count() == 0
        r = c.post(f"{base}/bulk", json={"questions": [{"question": "When do classes start?", "reference": "August 25."},
                                                        {"question": "What's the weather?", "expect": "decline"},
                                                        {"question": "Who do I call for transcripts?", "reference": "The Registrar, 806-742-3661."}]})
        assert r.status_code == 200 and [q["question"] for q in r.json()][0] == "When do classes start?"
        assert c.post(f"{base}/bulk", json={"questions": [{"question": "when do classes start?", "reference": "x"}]}).status_code == 400  # already there
        assert c.post(f"{base}/bulk", json={"questions": []}).status_code == 422
        qs = c.get(base).json()
        assert len(qs) == 3
        # edit, then delete
        qid = qs[0]["id"]
        assert c.patch(f"{base}/{qid}", json={"reference": "August 26."}).json()["reference"] == "August 26."
        assert c.delete(f"{base}/{qid}").json() == {"ok": True}
        assert c.delete(f"{base}/{qid}").status_code == 404
        assert [q["id"] for q in c.get(base).json()] == [qs[1]["id"], qs[2]["id"]]
        assert s.query(Activity).filter_by(action="release_check_question_deleted").count() == 1
    finally:
        app.dependency_overrides.clear()
