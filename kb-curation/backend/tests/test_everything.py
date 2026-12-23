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


def test_search_reaches_personal_kb_atlas_and_the_other_products(world, monkeypatch):
    """Your own files and notes, what your Claude conversations decided, and the products that are apps of their own:
    public ones for everyone, the rest for admins only; a product that is down is left out."""
    from app import everything, search_sources
    from app.atlas_models import AtlasItem, AtlasThread
    from app.models import PkChunk, PkProject, PkSource, User

    c, s, admin, who = world[0], world[1], world[2], world[6]
    lee = User(name="Lee", password_hash="x", personal_kb=True)
    s.add(lee)
    s.flush()
    mine, theirs = PkProject(owner_id=admin.id, name="Handbook"), PkProject(owner_id=lee.id, name="Lee's")
    s.add_all([mine, theirs])
    s.flush()
    note = PkSource(project_id=mine.id, user_id=admin.id, kind="note", title="Leave policy", text="x", status="ready", chunks=1)
    other = PkSource(project_id=theirs.id, user_id=lee.id, kind="note", title="Leave notes of Lee", text="x", status="ready", chunks=1)
    s.add_all([note, other])
    s.flush()
    s.add(PkChunk(source_id=note.id, project_id=mine.id, user_id=admin.id, position=0, text="Staff get twelve days of nursing leave each year."))
    t = AtlasThread(user_id=admin.id, origin="paste", external_id="a", title="HR chat", text="we give nursing leave", summary="Leave.", status="ready")
    s.add(t)
    s.flush()
    item = AtlasItem(user_id=admin.id, thread_id=t.id, kind="decision", text="Nursing leave stays at twelve days.", status="active", quote="we give nursing leave")
    s.add(item)
    s.commit()

    asked = []

    def get(url, params, token=""):
        asked.append((url, params, token))
        if "occupations" in url:
            return {"occupations": [{"soc_code": "29-1141", "title": "Registered Nurses", "employment_2024": 251840.0, "employment_2034": 290000.0,
                                     "percent_change": 15.2, "median_annual_wage": 90010.0, "education": "Bachelor's degree"}]}
        if "hard-skills" in url:
            return {"items": [{"name": "Nursing care", "share_in_demand": 0.04, "members": ["Patient care"]}]}
        if "rfi" in url:
            return {"results": [{"title": "Nursing program inquiry", "text": "Asked about the RN to BSN track", "href": "/rfi/responses/7", "meta": "response"},
                                {"title": "Bad link", "href": "javascript:alert(1)"}]}
        raise RuntimeError("down")
    monkeypatch.setattr(search_sources, "_get", get)
    monkeypatch.setenv("KB_SKILLS_API_URL", "https://skills.test/")
    monkeypatch.setenv("KB_SEARCH_SOURCES", '[{"key": "rfi", "label": "RFI", "url": "https://x.test/rfi/search", "token": "t0k"},'
                                             ' {"key": "compass", "label": "Compass", "url": "https://x.test/compass/search"}]')

    who["user"] = admin
    d = c.get("/api/search", params={"q": "nursing leave"}).json()
    assert [(h["title"], h["kb"], h["href"]) for h in d["personal"]] == [("Leave policy", "Handbook", f"/personal/{mine.id}?source={note.id}")]
    assert "twelve days of nursing leave" in d["personal"][0]["text"]
    assert [(h["title"], h["href"], h["meta"]) for h in d["atlas"]] == [("Nursing leave stays at twelve days.", f"/personal/atlas?item={item.id}", "decision · active")]
    d = c.get("/api/search", params={"q": "nurse"}).json()
    got = {(h["kb"], h["title"], h["meta"]) for h in d["products"]}
    assert got == {("Texas Skills & Pathfinder", "Registered Nurses", "occupation"), ("Texas Skills & Pathfinder", "Nursing care", "skill"),
                   ("RFI", "Nursing program inquiry", "response")}                               # Compass was down; the bad link was dropped
    assert all(h["external"] for h in d["products"]) and "251,840 Texas jobs in 2024" in d["products"][0]["text"]
    assert ("https://x.test/rfi/search", {"q": "nurse", "limit": 8}, "t0k") in asked
    assert "Other TTU Online products:" in everything.as_text(everything.search(s, admin, "nurse"))

    who["user"] = lee                                  # not an admin: public data only, and only her own files
    d = c.get("/api/search", params={"q": "nurse"}).json()
    assert {h["kb"] for h in d["products"]} == {"Texas Skills & Pathfinder"}
    d = c.get("/api/search", params={"q": "leave"}).json()
    assert [h["title"] for h in d["personal"]] == ["Leave notes of Lee"] and d["atlas"] == []
    monkeypatch.delenv("KB_SKILLS_API_URL")
    monkeypatch.delenv("KB_SEARCH_SOURCES")
    assert c.get("/api/search", params={"q": "nurse"}).json()["products"] == []
