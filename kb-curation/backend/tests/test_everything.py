"""One search across articles, Signal, visitors and Worklog, limited to what the person may open; the assistants' tools."""
from __future__ import annotations

import pytest

from tests.conftest import needs_db

pytestmark = needs_db


@pytest.fixture()
def world(env):
    from fastapi.testclient import TestClient

    from app.db import get_db
    from app.main import app
    from app.models import Chatbot, SnArticle, SnCategory, SpFeedback, User
    from app.signal_models import SignalItem, SignalTopic
    from app.users import current_user

    s, k12, sn = env
    online = Chatbot(key="ttu-online", name="TTU Online", description="")
    s.add(online)
    s.flush()
    fees = SnCategory(chatbot_id=k12.id, sys_id="c1", name="Fees", path="Fees")
    tech = SnCategory(chatbot_id=k12.id, sys_id="c2", name="Tech", path="Tech")
    s.add_all([fees, tech])
    s.flush()
    admin = User(name="Admin", password_hash="x", is_admin=True, personal_kb=True)
    sam = User(name="Sam", password_hash="x", cat_ids=[fees.id])                      # one category of K-12 only
    refund = SnArticle(chatbot_id=k12.id, category_id=fees.id, status="published", number="KB0001", title="Refund policy",
                       content="Tuition refunds are given within 30 days of enrollment.")
    laptop = SnArticle(chatbot_id=k12.id, category_id=tech.id, status="published", number="KB0002", title="Laptop loans",
                       content="A refund of the deposit follows when the laptop is returned.")
    other = SnArticle(chatbot_id=online.id, status="draft", number="KB0003", p_title="Refund appeals", p_content="How to appeal a refund decision.")
    t = SignalTopic(chatbot_id=k12.id, title="Refund deadlines", summary="When refunds end.")
    s.add_all([admin, sam, refund, laptop, other, t])
    s.flush()
    s.add_all([SignalItem(ext_id="i1", question="When is the last day for a refund?", topic_id=t.id),
               SpFeedback(chatbot_id=k12.id, article_id=refund.id, kind="request", name="Dana", email="", token="tk", ref="K12-00001",
                          subject="Refund not received", body="I asked for my refund two weeks ago.")])
    s.commit()
    who = {"user": admin}
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: who["user"]
    yield TestClient(app), s, admin, sam, refund, laptop, who
    app.dependency_overrides.clear()


def test_search_everything_within_what_you_may_open(world):
    c, s, admin, sam, refund, laptop, who = world
    p = c.post("/api/work/projects", json={"name": "KB work", "key": "KB"}).json()
    c.post(f"/api/work/projects/{p['id']}/issues", json={"title": "Rewrite the refund article"})
    r = c.get("/api/search", params={"q": "refund"}).json()
    assert [a["title"] for a in r["articles"]] == ["KB0001 · Refund policy", "KB0002 · Laptop loans", "KB0003 · Refund appeals"]   # title matches first
    assert r["articles"][0]["href"] == f"/k12/servicenow/article/{refund.id}" and "refunds are given" in r["articles"][0]["text"]
    assert [t["title"] for t in r["topics"]] == ["Refund deadlines"] and r["topics"][0]["meta"] == "1 question · open"
    assert [v["title"] for v in r["visitors"]] == ["K12-00001 · Refund not received"]
    assert [w["href"] for w in r["work"]] == ["/work/i/KB-1"] and r["total"] == 6
    assert c.get("/api/search", params={"q": "refund laptop"}).json()["articles"][0]["title"] == "KB0002 · Laptop loans"         # every word
    assert c.get("/api/search", params={"q": " "}).json()["total"] == 0

    who["user"] = sam                                       # one category: its articles and what visitors sent about them, nothing else
    r = c.get("/api/search", params={"q": "refund"}).json()
    assert [a["title"] for a in r["articles"]] == ["KB0001 · Refund policy"]
    assert r["topics"] == [] and r["work"] == [] and len(r["visitors"]) == 1


def test_the_assistants_reach_the_platform(world):
    from app import everything, work_core as core, work_tools
    from app.assistant import Scope, Turn, tool_names

    c, s, admin, sam, refund, laptop, who = world
    ctx = core.Ctx(admin, origin="connector")
    found = work_tools.BY_NAME["kb_search"].run(s, ctx, {"query": "refund"})
    assert "KB0001 · Refund policy" in found and f"[article id {refund.id}]" in found and "Refund deadlines" in found
    text = work_tools.BY_NAME["kb_read_article"].run(s, ctx, {"article": "kb0001"})
    assert text.startswith("KB0001 · Refund policy") and "within 30 days" in text and "TTU K-12" in text
    assert everything.read_article(s, sam, str(laptop.id)).startswith("There is no article")        # outside Sam's category

    turn = Turn(s, Scope(project_ids=[], source_ids=None, title="Notes", user_id=sam.id))
    assert {"search_platform", "read_article"} <= set(tool_names(turn.scope))
    out, short, failed = turn.run("search_platform", {"query": "refund"})
    assert not failed and "Refund policy" in out and "Laptop loans" not in out and short == "2 results across the platform"
    out, short, failed = turn.run("read_article", {"article": str(refund.id)})
    assert not failed and "within 30 days" in out and short.startswith("KB0001")
