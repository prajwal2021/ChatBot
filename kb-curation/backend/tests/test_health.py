"""Article health: one score from Signal, the support site, Try in chatbot, age and dates; owner and review-by."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.conftest import needs_db

pytestmark = needs_db


@pytest.fixture()
def hc(env):
    from fastapi.testclient import TestClient

    from app.db import get_db
    from app.main import app
    from app.models import SnArticle, SnCategory, User
    from app.users import current_user

    s, bot, sn = env
    admin = User(name="Admin", password_hash="x", is_admin=True)
    sam = User(name="Sam", password_hash="x", kb_ids=[bot.id])
    out = User(name="Outsider", password_hash="x")
    cat = SnCategory(chatbot_id=bot.id, sys_id="c1", name="Fees", path="Fees")
    s.add_all([admin, sam, out, cat])
    s.flush()
    from app.models import now
    fresh = dict(chatbot_id=bot.id, category_id=cat.id, status="published", content="Text.", reviewed_at=now())
    good = SnArticle(number="KB1", title="Refunds", **fresh)
    bad = SnArticle(number="KB2", title="Testing dates", **(fresh | {"valid_to": "2020-01-01", "reviewed_at": now() - timedelta(days=800)}))
    draft = SnArticle(number="KB3", chatbot_id=bot.id, category_id=cat.id, status="draft", p_title="New", p_content="x")
    s.add_all([good, bad, draft])
    s.commit()
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: admin
    yield TestClient(app), s, bot, good, bad, draft, sam, out
    app.dependency_overrides.clear()


def test_score_reasons_and_report(hc):
    from app.models import SpFeedback, SpStat, TryLog
    from app.signal_models import SignalItem, SignalTopic

    c, s, bot, good, bad, draft, sam, out = hc
    r = c.get("/api/chatbots/k12/servicenow/health").json()
    assert r["total"] == 2 and r["counts"] == {"good": 1, "watch": 1, "attention": 0} and r["no_owner"] == 2
    assert [a["number"] for a in r["articles"]] == ["KB2"]                      # only articles with something to look at
    assert r["articles"][0]["score"] == 55 and len(r["articles"][0]["reasons"]) == 2
    assert {p["name"] for p in r["people"]} == {"Admin", "Sam"}                 # people who can open the KB

    # everything else the platform knows now counts against it
    t = SignalTopic(chatbot_id=bot.id, title="SAT", article_id=bad.id)
    s.add_all([t, SpStat(article_id=bad.id, views=40, helpful=1, not_helpful=3),
               SpFeedback(chatbot_id=bot.id, article_id=bad.id, kind="feedback", name="V", email="", token="tok1"),
               TryLog(chatbot_id=bot.id, article_id=bad.id, question="q", answer="a", verdict="no")])
    s.flush()
    s.add_all([SignalItem(ext_id="x1", question="When is the SAT?", topic_id=t.id), SignalItem(ext_id="x2", question="ACT?", topic_id=t.id)])
    s.commit()
    d = c.get(f"/api/servicenow/articles/{bad.id}").json()["health"]
    assert d["level"] == "attention" and d["score"] == 0 and d["facts"]["questions"] == 2 and d["facts"]["views"] == 40
    text = " ".join(d["reasons"])
    for part in ("Signal", "valid-to", "3 of 4 visitors", "not answered yet", "chatbot didn't answer"):
        assert part in text
    assert c.get(f"/api/servicenow/articles/{draft.id}").json()["health"] is None   # a draft has no health yet
    assert c.get(f"/api/servicenow/articles/{good.id}").json()["health"]["score"] == 100

    # a topic the chatbot now answers no longer counts
    t.recheck = {"total": 1, "judged": 1, "fixed": 1}
    s.commit()
    assert "Signal" not in " ".join(c.get(f"/api/servicenow/articles/{bad.id}").json()["health"]["reasons"])


def test_owner_and_review_by(hc):
    c, s, bot, good, bad, draft, sam, out = hc
    yesterday = (date.today() - timedelta(days=2)).isoformat()
    d = c.patch(f"/api/servicenow/articles/{good.id}/care", json={"owner_id": sam.id, "review_due": yesterday}).json()
    assert d["owner"] == "Sam" and d["review_due"] == yesterday and "Review was due" in d["health"]["reasons"][0]
    assert d["history"][0]["action"] == "care_changed"
    assert c.patch(f"/api/servicenow/articles/{good.id}/care", json={"owner_id": out.id}).status_code == 400   # can't open the KB
    r = c.get("/api/chatbots/k12/servicenow/health").json()
    assert r["overdue"] == 1 and r["no_owner"] == 1
    d = c.patch(f"/api/servicenow/articles/{good.id}/care", json={"review_due": None}).json()          # only the date is cleared
    assert d["review_due"] is None and d["owner"] == "Sam" and d["health"]["score"] == 100
