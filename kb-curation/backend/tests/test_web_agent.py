"""Spinning up a knowledge base and its chatbot: a new KB started from another KB's category, a web chatbot made for
it, linked at the first release, and listed for the chatbot server with what it needs to answer."""
from __future__ import annotations

import io

import pytest
from conftest import needs_db

pytestmark = needs_db

TOKEN = "test-feed-token"


@pytest.fixture()
def feed_on(monkeypatch):
    from app import cb_api, chatbot_kb, web_agent
    for m in (cb_api, chatbot_kb, web_agent):
        monkeypatch.setattr(m, "CHATBOT_FEED_TOKEN", TOKEN)
    monkeypatch.setattr(web_agent, "SUPPORT_SITE_URL", "https://kb.example.edu/kb-curation")
    monkeypatch.delenv("CHATBOT_PUBLIC_URL", raising=False)


def _source_kb(s, bot):
    """TTU Online-like: a category made in KB Curation holding its article directly, as Ryan made Career Learning Academy."""
    from app.models import SnArticle, SnCategory
    cla = SnCategory(chatbot_id=bot.id, sys_id="kbc-" + "a" * 28, name="Career Learning Academy", path="Career Learning Academy")
    other = SnCategory(chatbot_id=bot.id, sys_id="b" * 32, name="Admissions", path="Admissions")
    s.add_all([cla, other]); s.flush()
    s.add_all([SnArticle(chatbot_id=bot.id, category_id=cla.id, status="published", number="KB9001", title="Career Learning Academy",
                         content="The Career Learning Academy offers short career courses. Call 806-555-0199 to enroll.", sn_content="x"),
               SnArticle(chatbot_id=bot.id, category_id=other.id, status="published", number="KB9002", title="How to apply",
                         content="Apply online.", sn_content="x")])
    s.commit()
    return cla


def _feed(client, path=""):
    return client.get(f"/api/chatbot-feed{path}", headers={"X-Feed-Token": TOKEN})


def test_kb_then_chatbot_then_link(env, api_client, feed_on):
    from app.models import Chatbot, SnArticle
    s, src_bot, sn = env
    cla = _source_kb(s, src_bot)

    # 1. a knowledge base, started from the Career Learning Academy category of another one
    r = api_client.post("/api/chatbots", json={"name": "Career Learning Academy", "description": "Short career courses",
                                               "direct_feed": True, "copy_from": src_bot.key, "copy_category_id": cla.id})
    assert r.status_code == 200, r.text
    assert r.json()["key"] == "career-learning-academy" and r.json()["copied"]["articles"] == 1
    kb = s.query(Chatbot).filter_by(key="career-learning-academy").one()
    assert kb.direct_feed
    arts = s.query(SnArticle).filter_by(chatbot_id=kb.id).all()
    assert [a.title for a in arts] == ["Career Learning Academy"] and arts[0].status == "published"
    assert s.query(SnArticle).filter_by(chatbot_id=src_bot.id).count() == 2           # the source is not changed

    st = api_client.get("/api/chatbots/career-learning-academy/web-agent").json()
    assert st["agent"] is None and st["version"] is None and st["published"] == 1 and not st["builtin"]
    assert st["url"] == "https://kb.example.edu/chatbot/chat/career-learning-academy"
    assert api_client.get("/api/chatbots/career-learning-academy/home").json()["chat_url"] is None     # no chatbot yet

    # 2. its chatbot: saved, listed for the chatbot server, but nothing to read until the first release
    body = {"display_name": "Career Learning Academy", "tagline": "Ask about career courses.", "greeting": "Hi! Ask me about the academy.",
            "covers": "Career Learning Academy courses, enrollment and costs", "contact_phone": "806-555-0199",
            "contact_email": "cla@ttu.edu", "suggestions": ["What courses are offered?", "", "How do I enroll?"]}
    r = api_client.put("/api/chatbots/career-learning-academy/web-agent", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["agent"]["suggestions"] == ["What courses are offered?", "How do I enroll?"]
    assert r.json()["feed_on"] is False
    agents = _feed(api_client).json()["agents"]
    assert [a["key"] for a in agents] == ["career-learning-academy"]
    a = agents[0]
    assert a["greeting"].startswith("Hi!") and a["full_kb"] and a["contact"] == {"phone": "806-555-0199", "email": "cla@ttu.edu"}
    assert "career" in a["scope_words"] and "academy" in a["scope_words"]
    assert "Career Learning Academy assistant" in a["guardrails"] and "806-555-0199" in a["guardrails"]
    assert _feed(api_client, "/career-learning-academy").json()["enabled"] is False
    # its Home page and the all-KBs page link straight to it
    url = "https://kb.example.edu/chatbot/chat/career-learning-academy"
    assert api_client.get("/api/chatbots/career-learning-academy/home").json()["chat_url"] == url
    links = {k["key"]: k["chat_url"] for k in api_client.get("/api/home").json()["kbs"]}
    assert links["career-learning-academy"] == url
    assert links[src_bot.key] == (f"https://kb.example.edu/chatbot/chat/{src_bot.key}" if src_bot.key in ("k12", "ttu-online", "lms") else None)

    # 3. the first release links them: the chatbot reads this knowledge base
    sn.publish_version(s, kb, "First release", "Pat")
    st = api_client.get("/api/chatbots/career-learning-academy/web-agent").json()
    assert st["feed_on"] and st["version"] == 1 and st["entries"] == 1
    status = _feed(api_client, "/career-learning-academy").json()
    assert status["enabled"] and status["version"] == 1
    doc = _feed(api_client, "/career-learning-academy/document")
    assert doc.status_code == 200
    from docx import Document
    text = "\n".join(p.text for p in Document(io.BytesIO(doc.content)).paragraphs)
    assert "Career Learning Academy" in text and "806-555-0199" in text and "How to apply" not in text


def test_switch_turned_off_on_purpose_stays_off(env, api_client, feed_on):
    from app import chatbot_kb as cb
    from app.models import Chatbot, SnArticle
    s, _, sn = env
    api_client.post("/api/chatbots", json={"name": "Graduate School", "direct_feed": True})
    kb = s.query(Chatbot).filter_by(key="graduate-school").one()
    s.add(SnArticle(chatbot_id=kb.id, status="published", number="KB1", title="Deadlines", content="Apply by March 1.", sn_content="x"))
    s.commit()
    sn.publish_version(s, kb, "", "Pat")
    api_client.put("/api/chatbots/graduate-school/web-agent", json={"display_name": "Grad School"})
    assert api_client.get("/api/chatbots/graduate-school/web-agent").json()["feed_on"]
    cb.set_feed(s, kb, False, "Pat")                                 # someone switched it off
    s.add(SnArticle(chatbot_id=kb.id, status="published", number="KB2", title="Fees", content="$75.", sn_content="x"))
    s.commit()
    sn.publish_version(s, kb, "", "Pat")
    assert not api_client.get("/api/chatbots/graduate-school/web-agent").json()["feed_on"]   # a release doesn't undo that
    r = api_client.put("/api/chatbots/graduate-school/web-agent", json={"display_name": "Grad School", "enabled": True})
    assert r.json()["feed_on"]                                        # saving the chatbot on is a deliberate choice

    api_client.put("/api/chatbots/graduate-school/web-agent", json={"display_name": "Grad School", "enabled": False})
    assert _feed(api_client).json()["agents"] == []                    # off: the chatbot server drops it


def test_builtin_chatbots_are_not_redefined(env, api_client, feed_on):
    r = api_client.put("/api/chatbots/k12/web-agent", json={"display_name": "K-12 copy"})
    assert r.status_code == 400 and "built into" in r.json()["detail"]
    assert api_client.get("/api/chatbots/k12/web-agent").json()["builtin"] is True


def test_bad_input_and_feed_token(env, api_client, feed_on):
    from app.models import Chatbot
    s, _, _ = env
    s.add(Chatbot(key="new-kb", name="New KB", description="", direct_feed=True)); s.commit()
    r = api_client.put("/api/chatbots/new-kb/web-agent", json={"display_name": "New", "contact_email": "not-an-email"})
    assert r.status_code == 400
    r = api_client.put("/api/chatbots/new-kb/web-agent", json={"display_name": "New", "contact_url": "javascript:alert(1)"})
    assert r.status_code == 400
    assert api_client.get("/api/chatbot-feed", headers={"X-Feed-Token": "wrong"}).status_code == 403
    r = api_client.post("/api/chatbots", json={"name": "Bad copy", "copy_from": "k12", "copy_category_id": 999999})
    assert r.status_code == 400


def test_new_kb_works_like_ttu_online(env, api_client, feed_on):
    """A new knowledge base has its own chatbot KB: the copied articles wait in Chatbot review, then a published
    chatbot KB version links its web chatbot."""
    from app import chatbot_kb as cb
    from app.models import CbEntry, Chatbot
    s, src_bot, sn = env
    cla = _source_kb(s, src_bot)
    r = api_client.post("/api/chatbots", json={"name": "Career Learning Academy", "copy_from": src_bot.key, "copy_category_id": cla.id})
    assert r.status_code == 200, r.text
    assert r.json()["direct_feed"] is False and r.json()["copied"]["chatbot_review"] == 1
    kb = s.query(Chatbot).filter_by(key="career-learning-academy").one()
    assert [(e.status, e.p_kind, e.p_title) for e in s.query(CbEntry).filter_by(chatbot_id=kb.id)] == [("proposed", "new", "Career Learning Academy")]
    api_client.put("/api/chatbots/career-learning-academy/web-agent", json={"display_name": "Career Learning Academy"})
    assert not api_client.get("/api/chatbots/career-learning-academy/web-agent").json()["feed_on"]

    cb.approve(s, s.query(CbEntry).filter_by(chatbot_id=kb.id).one(), "Pat")               # Chatbot review
    assert api_client.get("/api/chatbots/career-learning-academy/release-check").json()["ok"]  # no test questions: not required
    assert api_client.post("/api/chatbots/career-learning-academy/chatbot/publish", json={"note": "first"}).json()["number"] == 1
    st = api_client.get("/api/chatbots/career-learning-academy/web-agent").json()
    assert st["feed_on"] and st["version"] == 1 and not st["direct"]
    assert _feed(api_client, "/career-learning-academy").json()["enabled"]


def test_a_kb_reading_releases_gets_its_own_chatbot_kb(env, api_client, feed_on):
    """Career Learning Academy was made reading each release: it gets its own chatbot KB, version 1 published at once
    with the same articles, so its live chatbot keeps answering."""
    from app import chatbot_kb as cb
    from app.models import Chatbot, SnArticle
    s, src_bot, sn = env
    cla = _source_kb(s, src_bot)
    api_client.post("/api/chatbots", json={"name": "Career Learning Academy", "direct_feed": True, "copy_from": src_bot.key, "copy_category_id": cla.id})
    kb = s.query(Chatbot).filter_by(key="career-learning-academy").one()
    s.add(SnArticle(chatbot_id=kb.id, status="published", number="KB2", title="Staff notes", content="Internal only.", sn_content="x", labels=["Internal only"]))
    s.commit()
    api_client.put("/api/chatbots/career-learning-academy/web-agent", json={"display_name": "Career Learning Academy"})
    sn.publish_version(s, kb, "First release", "Pat")
    assert _feed(api_client, "/career-learning-academy").json()["enabled"]

    v = cb.own_chatbot_kb(s, kb, "Pat")
    s.refresh(kb)
    assert not kb.direct_feed and v.number == 1 and [i["title"] for i in v.items] == ["Career Learning Academy"]
    status = _feed(api_client, "/career-learning-academy").json()
    assert status["enabled"] and status["version"] == 1 and status["entries"] == 1
    from docx import Document
    doc = _feed(api_client, "/career-learning-academy/document")
    assert "806-555-0199" in "\n".join(p.text for p in Document(io.BytesIO(doc.content)).paragraphs)
    # from now on its menus and Home look like TTU Online's: chatbot review and publishing
    me = {b["key"]: b for b in api_client.get("/api/chatbots").json()}
    assert me["career-learning-academy"]["direct_feed"] is False
    assert api_client.get("/api/chatbots/career-learning-academy/home").json()["chatbot"]["direct"] is False
    with pytest.raises(cb.CbError):
        cb.own_chatbot_kb(s, kb, "Pat")
