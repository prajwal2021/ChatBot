"""Signal: AgentScope's flagged answers pulled in, grouped into topics per KB, filed as Worklog issues, resolved."""
from __future__ import annotations

import numpy as np
import pytest

from tests.conftest import needs_db

pytestmark = needs_db


def _feed(*rows):
    out = []
    for n, (agent, q, kind) in enumerate(rows):
        out.append({"id": f"lv-{n}", "trace_id": f"t{n}", "source": "elevenlabs" if " " in agent else "ttu_chatbot",
                    "agent": agent, "asked_at": f"2026-12-{10 + n % 3:02d}T15:00:00", "question": q,
                    "answer": "The available information does not specify that.", "failure_type": kind,
                    "root_cause": "The KB has no testing calendar.", "suggested_answer": "SAT dates are ..."})
    return out


@pytest.fixture()
def sig(env, monkeypatch):
    from fastapi.testclient import TestClient

    from app import ai, personal, signal_api
    from app.db import get_db
    from app.main import app
    from app.models import Chatbot, User
    from app.users import current_user

    s, k12, sn = env
    online = Chatbot(key="ttu-online", name="TTU Online", description="")
    admin = User(name="Admin", password_hash="x", is_admin=True)
    sme = User(name="Sam", password_hash="x", kb_ids=[k12.id])
    s.add_all([online, admin, sme])
    s.commit()

    # embeddings by topic word, so "SAT"/"ACT" questions are alike and "portal" ones are not
    def embed(texts):
        out = []
        for t in texts:
            low = t.lower()
            v = np.array([("sat" in low or "act" in low or "testing" in low) * 1.0, ("portal" in low) * 1.0, 0.1],
                         dtype=np.float32)
            out.append(v)
        return out

    monkeypatch.setattr(personal, "embed", embed)
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "ask_json", lambda system, user, **k: {"topics": [
        {"id": int(b.split(":")[0].split()[-1]), "title": "SAT and ACT testing dates" if "SAT" in b or "ACT" in b
         else "Parent portal account setup", "summary": "When the tests are."} for b in user.split("\n\n")]})
    who = {"user": admin}
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: who["user"]
    yield TestClient(app), s, signal_api, k12, online, admin, sme, who
    app.dependency_overrides.clear()


def test_pull_groups_questions_by_kb_and_meaning(sig):
    c, s, signal_api, k12, online, admin, sme, who = sig
    feed = _feed(("k12", "When is the SAT this spring?", "kb_gap"),
                 ("TTU K-12", "What are the ACT testing dates?", "kb_gap"),
                 ("k12", "How do I make a parent portal account?", "kb_gap"),
                 ("ttu-online", "When is the SAT?", "incomplete"),
                 ("CLA", "Who teaches welding?", "kb_gap"))
    got = signal_api.pull(s, feed)
    assert got == {"added": 5, "updated": 0, "removed": 0}
    signal_api.cluster(s)
    signal_api.name_topics(s)

    k = c.get("/api/signal/topics", params={"kb": "k12"}).json()["topics"]
    assert sorted((t["title"], t["count"]) for t in k) == [("How do I make a parent portal account?", 1), ("SAT and ACT testing dates", 2)]
    sat = next(t for t in k if t["count"] == 2)
    assert sat["channels"] == {"Chat": 1, "Phone (ElevenLabs)": 1} and sat["gap"] == 2
    # the same question on another KB is another topic; an agent with no KB here goes to "other", admins only
    assert len(c.get("/api/signal/topics", params={"kb": "ttu-online"}).json()["topics"]) == 1
    assert len(c.get("/api/signal/topics", params={"kb": "other"}).json()["topics"]) == 1
    who["user"] = sme
    assert [g["key"] for g in c.get("/api/signal/overview").json()["kbs"]] == ["k12"]
    assert c.get("/api/signal/topics", params={"kb": "ttu-online"}).status_code == 404
    assert c.get("/api/signal/topics", params={"kb": "other"}).status_code == 404

    # AgentScope re-judges one as fine: it leaves (and its emptied topic goes); a new SAT question joins the topic
    feed2 = [f for f in feed if f["id"] != "lv-2"]
    feed2.append({**feed[0], "id": "lv-9", "trace_id": "t9", "question": "Is there a testing calendar for the SAT?"})
    assert signal_api.pull(s, feed2) == {"added": 1, "updated": 4, "removed": 1}
    signal_api.cluster(s)
    signal_api.prune(s)
    who["user"] = admin
    assert [t["count"] for t in c.get("/api/signal/topics", params={"kb": "k12"}).json()["topics"]] == [3]

def test_file_a_topic_as_an_issue_and_resolve_it(sig):
    c, s, signal_api, k12, online, admin, sme, who = sig
    signal_api.pull(s, _feed(("k12", "When is the SAT this spring?", "kb_gap"), ("k12", "ACT testing dates?", "kb_gap")))
    signal_api.cluster(s)
    signal_api.name_topics(s)
    t = c.get("/api/signal/topics", params={"kb": "k12"}).json()["topics"][0]
    p = c.post("/api/work/projects", json={"name": "K-12 KB", "key": "KB", "members": [{"user_id": sme.id, "role": "editor"}]}).json()
    assert [x["name"] for x in c.get("/api/signal/projects").json()["projects"]] == ["K-12 KB"]

    r = c.post(f"/api/signal/topics/{t['id']}/file", json={"project_id": p["id"], "assignee_id": sme.id, "priority": "high"}).json()
    assert r["issue"]["key"] == "KB-1" and r["topic"]["status"] == "filed"
    issue = c.get("/api/work/issues/KB-1").json()
    assert issue["title"] == "KB gap: SAT and ACT testing dates" and issue["assignee"] == "Sam"
    assert "When is the SAT this spring?" in issue["description"] and "Suggested answer" in issue["description"]
    assert "signal" in issue["labels"] and "k12" in issue["labels"]
    assert c.post(f"/api/signal/topics/{t['id']}/file", json={"project_id": p["id"]}).status_code == 409

    # the SME finishes the issue: the topic shows as resolved, and later questions are counted against it
    c.patch(f"/api/work/issues/{issue['id']}", json={"status": "done"})
    assert c.get("/api/signal/topics", params={"kb": "k12", "status": "resolved"}).json()["topics"][0]["id"] == t["id"]
    # a filed topic keeps its questions even when AgentScope stops listing them
    assert signal_api.pull(s, []) == {"added": 0, "updated": 0, "removed": 0}


def test_dismiss_merge_and_move(sig):
    c, s, signal_api, k12, online, admin, sme, who = sig
    signal_api.pull(s, _feed(("k12", "When is the SAT?", "kb_gap"), ("k12", "Parent portal login?", "kb_gap"),
                             ("k12", "My portal password?", "intent_mismatch")))
    signal_api.cluster(s)
    topics = c.get("/api/signal/topics", params={"kb": "k12"}).json()["topics"]
    portal = next(t for t in topics if t["count"] == 2)
    sat = next(t for t in topics if t["count"] == 1)
    d = c.post(f"/api/signal/topics/{sat['id']}/status", json={"status": "dismissed", "reason": "College Board's"}).json()
    assert d["topic"]["status"] == "dismissed" and d["topic"]["dismissed_reason"] == "College Board's"
    assert len(c.get("/api/signal/topics", params={"kb": "k12"}).json()["topics"]) == 1
    c.post(f"/api/signal/topics/{sat['id']}/status", json={"status": "open"})
    m = c.post("/api/signal/topics/merge", json={"into": portal["id"], "ids": [sat["id"]]}).json()
    assert m["topic"]["count"] == 3
    item = m["items"][0]
    new = c.post(f"/api/signal/items/{item['id']}/move", json={}).json()["topic_id"]
    assert c.get(f"/api/signal/topics/{new}").json()["topic"]["count"] == 1
    c.post(f"/api/signal/topics/{new}/rename", json={"title": "SAT dates"})
    assert c.get(f"/api/signal/topics/{new}").json()["topic"]["title"] == "SAT dates"
    # a moved question stays where it was put when clustering runs again
    signal_api.cluster(s)
    assert c.get(f"/api/signal/topics/{new}").json()["topic"]["count"] == 1


def test_kb_for_agent():
    from app.signal_api import kb_key_for
    assert [kb_key_for(a) for a in ("k12", "TTU K-12", "Ava - TTU Online", "lms", "TTU Graduate", "CLA")] == \
        ["k12", "k12", "ttu-online", "lms", None, None]
    # knowledge bases added later are found by their key or name
    kbs = {"k12": "TTU K-12", "ttu-online": "TTU Online", "lms": "Learning Management System",
           "career-learning-academy": "Career Learning Academy"}
    assert [kb_key_for(a, kbs) for a in ("career-learning-academy", "Ava - Career Learning Academy", "Ava - TTU Online",
                                         "TTU K-12", "TTU Graduate", "CLA")] == \
        ["career-learning-academy", "career-learning-academy", "ttu-online", "k12", None, None]


def test_new_kb_takes_its_agents_questions(sig):
    """A knowledge base added later (Career Learning Academy) gets its phone agent's questions on the next pull,
    regrouped with its own topics; a question in a topic an issue tracks stays where it is."""
    from app.models import Chatbot
    from app.signal_models import SignalItem, SignalTopic
    c, s, signal_api, *_ = sig
    feed = _feed(("Ava - Career Learning Academy", "How do I log in to the course portal?", "kb_gap"),
                 ("Ava - Career Learning Academy", "Who teaches welding?", "kb_gap"))
    signal_api.pull(s, feed)
    signal_api.cluster(s)
    items = list(s.query(SignalItem).order_by(SignalItem.ext_id))
    assert [i.chatbot_id for i in items] == [None, None]
    filed = s.get(SignalTopic, items[1].topic_id)
    filed.status = "filed"
    s.commit()

    cla = Chatbot(key="career-learning-academy", name="Career Learning Academy", description="")
    s.add(cla)
    s.commit()
    assert signal_api.pull(s, feed)["updated"] == 2
    signal_api.cluster(s)
    first, second = list(s.query(SignalItem).order_by(SignalItem.ext_id))
    assert first.chatbot_id == second.chatbot_id == cla.id
    assert s.get(SignalTopic, first.topic_id).chatbot_id == cla.id      # regrouped under the new KB
    assert second.topic_id == filed.id                                  # tracked by an issue: left alone


def test_chatter_is_not_a_signal_item(sig):
    _, s, signal_api, *_ = sig
    from app.signal_models import SignalItem
    for q in ("No, thank you.", "Yes, please.", "FLAG", "Okay, bye!", "That's all, thanks so much. Have a great day.", "Yes, still here. Still checking."):
        assert signal_api.is_chatter(q), q
    for q in ("Enrollment.", "What is the SAT testing schedule?", "Both of 'em need a portal"):
        assert not signal_api.is_chatter(q), q
    signal_api.pull(s, _feed(("TTU K-12", "No, thank you.", "intent_mismatch"), ("k12", "When is the SAT?", "kb_gap")))
    assert [i.question for i in s.query(SignalItem)] == ["When is the SAT?"]


def test_regroup_and_naming_order(sig):
    _, s, signal_api, *_ = sig
    from app.signal_models import SignalItem, SignalTopic
    signal_api.pull(s, _feed(("k12", "When is the SAT?", "kb_gap"), ("k12", "ACT testing dates?", "kb_gap"),
                             ("k12", "SAT schedule", "kb_gap"), ("k12", "parent portal login", "kb_gap")))
    signal_api.cluster(s)
    # every question its own topic, as a too-strict similarity would leave them
    for i in s.query(SignalItem):
        t = SignalTopic(chatbot_id=i.chatbot_id, title=i.question, status="open", centroid=i.embedding)
        s.add(t)
        s.flush()
        i.topic_id = t.id
    s.query(SignalTopic).filter(~SignalTopic.id.in_(s.query(SignalItem.topic_id))).delete(synchronize_session=False)
    s.commit()
    assert s.query(SignalTopic).count() == 4
    got = signal_api.regroup(s)
    assert got["regrouped"] == 4 and got["topics"] == 2
    signal_api.name_topics(s)
    titles = {t.title: t.named for t in s.query(SignalTopic)}
    assert titles == {"SAT and ACT testing dates": True, "parent portal login": False}   # one question: not sent to the AI


def test_topic_to_draft_article_and_asked_again(sig, monkeypatch):
    """The loop: a topic becomes a draft article, and once it is published the chatbot is asked the questions again."""
    from app import chat_test, signal_loop
    from app.models import SnArticle, SnCategory
    from tests.conftest import DB
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    c, s, signal_api, k12, online, admin, sme, who = sig
    cat = SnCategory(chatbot_id=k12.id, sys_id="c1", name="Testing", path="Testing")
    old = SnArticle(chatbot_id=k12.id, status="published", number="KB001", title="SAT and ACT testing", content="Old text about SAT testing.")
    s.add_all([cat, old])
    s.commit()
    signal_api.pull(s, _feed(("k12", "When is the SAT this spring?", "kb_gap"), ("k12", "ACT testing dates?", "kb_gap")))
    signal_api.cluster(s)
    signal_api.name_topics(s)
    t = c.get("/api/signal/topics", params={"kb": "k12"}).json()["topics"][0]
    assert t["article"] is None and t["recheck"] is None

    got = c.get(f"/api/signal/topics/{t['id']}/articles").json()                    # the article that looks like it is about this
    assert [a["number"] for a in got["articles"]] == ["KB001"] and got["suggested_answer"] == "SAT dates are ..."
    assert got["categories"] == [{"id": cat.id, "path": "Testing"}]

    p = c.post("/api/work/projects", json={"name": "K-12 KB", "key": "KB"}).json()
    c.post(f"/api/signal/topics/{t['id']}/file", json={"project_id": p["id"]})
    r = c.post(f"/api/signal/topics/{t['id']}/draft", json={"category_id": cat.id}).json()["article"]
    a = s.get(SnArticle, r["id"])
    assert a.status == "draft" and a.p_content == "SAT dates are ..." and a.p_title == "SAT and ACT testing dates" and r["in_chatbot"] is False
    issue = c.get("/api/work/issues/KB-1").json()                                    # the issue knows its topic, and hears about the draft
    assert issue["signal"]["id"] == t["id"] and issue["signal"]["article"]["id"] == a.id and issue["signal"]["questions"] == 2
    assert "A draft is in KB Curation" in issue["comments"][-1]["text"]

    # tie it to the existing article instead: the suggested answer becomes a pending change on it
    assert c.post(f"/api/signal/topics/{t['id']}/article", json={"article_id": old.id}).json()["article"]["number"] == "KB001"
    c.post(f"/api/signal/topics/{t['id']}/draft", json={})
    s.refresh(old)
    assert old.status == "published" and old.p_stage == "draft" and old.p_content.endswith("SAT dates are ...") and old.content == "Old text about SAT testing."
    assert c.post(f"/api/signal/topics/{t['id']}/draft", json={}).status_code == 409   # not twice

    # published and in the chatbot: the questions are asked again and judged
    monkeypatch.setattr(signal_loop, "SessionLocal", sessionmaker(create_engine(DB), expire_on_commit=False))
    monkeypatch.setattr(signal_loop, "_ask", lambda key, q: "The SAT is on March 8." if "SAT" in q else "I don't have that.")
    monkeypatch.setattr(signal_loop.ai, "ask_json", lambda system, user, **k: {"verdict": "not" if "I don't have that" in user else "answered", "reason": "r"})
    monkeypatch.setattr(chat_test, "freshness", lambda db, bot: {"chatbot_version": 3, "state": "current"})
    s.commit()
    out = signal_loop.recheck(t["id"], "Pat")
    assert (out["total"], out["fixed"], out["chatbot_version"]) == (2, 1, 3)
    s.expire_all()
    got = c.get(f"/api/signal/topics/{t['id']}").json()["topic"]
    assert got["status"] == "filed" and got["verified"] is False and got["recheck"]["fixed"] == 1
    assert "1 of 2 answered" in c.get("/api/work/issues/KB-1").json()["comments"][-1]["text"]

    monkeypatch.setattr(signal_loop, "_ask", lambda key, q: "The SAT is on March 8 and the ACT on April 12.")
    signal_loop.recheck(t["id"], "Signal")
    s.expire_all()
    got = c.get(f"/api/signal/topics/{t['id']}").json()["topic"]
    assert got["verified"] is True and got["status"] == "resolved"                   # fixed, with the issue still open
    from app.gate_models import GateQuestion                                         # and the release check keeps asking them
    qs = s.query(GateQuestion).order_by(GateQuestion.id).all()
    assert [(q.question, q.source) for q in qs] == [("ACT testing dates?", "Signal"), ("When is the SAT this spring?", "Signal")] or \
        sorted(q.question for q in qs) == ["ACT testing dates?", "When is the SAT this spring?"]
    assert all(q.reference and q.expect == "answer" for q in qs)

    # the automatic check waits for a publish that is newer than the last check and has reached the chatbot
    topic_row = s.get(signal_api.SignalTopic, t["id"])
    assert signal_loop.due(s, topic_row) is False                                     # the article still has a pending change
