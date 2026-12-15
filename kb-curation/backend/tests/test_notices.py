"""The bell: what each person is told about, and never about their own actions."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.conftest import needs_db

pytestmark = needs_db


@pytest.fixture()
def nc(env):
    from fastapi.testclient import TestClient

    from app.db import get_db
    from app.main import app
    from app.models import SnArticle, SnCategory, User
    from app.users import current_user

    s, bot, sn = env
    bot.support_on = True
    ana = User(name="Ana", password_hash="x", is_admin=True, personal_kb=True)
    ben = User(name="Ben", password_hash="x", kb_ids=[bot.id], personal_kb=True)
    cat = SnCategory(chatbot_id=bot.id, sys_id="c1", name="Fees", path="Fees")
    s.add_all([ana, ben, cat])
    s.flush()
    art = SnArticle(chatbot_id=bot.id, category_id=cat.id, status="published", number="KB1", title="Refunds", content="Text.", support_shown=True)
    s.add(art)
    s.commit()
    who = {"user": ana}
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: who["user"]
    yield TestClient(app), s, bot, art, ana, ben, who
    app.dependency_overrides.clear()


def _titles(c):
    return [n["title"] for n in c.get("/api/notices").json()["notices"]]


def test_worklog_owner_and_visitors(nc):
    c, s, bot, art, ana, ben, who = nc
    p = c.post("/api/work/projects", json={"name": "KB work", "key": "KB", "members": [{"user_id": ben.id, "role": "editor"}]}).json()
    it = c.post(f"/api/work/projects/{p['id']}/issues", json={"title": "Fix refunds", "assignee_id": ben.id}).json()
    c.post(f"/api/work/issues/{it['id']}/comments", json={"text": "See the new policy."})
    c.patch(f"/api/servicenow/articles/{art.id}/care", json={"owner_id": ben.id, "review_due": (date.today() - timedelta(days=1)).isoformat()})
    assert c.get("/api/notices").json()["unseen"] == 0                           # Ana did all of it: nothing for her

    who["user"] = ben
    got = c.get("/api/notices").json()
    assert got["unseen"] == 4
    assert _titles(c) == ["Review due: KB1 · Refunds", "Ana made you the owner of KB1 · Refunds",
                          "Ana commented on KB-1: Fix refunds", "Ana assigned you KB-1: Fix refunds"]
    assert got["notices"][3]["href"] == "/work/i/KB-1" and got["notices"][0]["href"] == f"/k12/servicenow/article/{art.id}"
    assert c.get("/api/notices").json()["unseen"] == 4                           # the due date is told once, not on every look

    # a visitor's comment on the article reaches its owner; Ben finishing the issue reaches Ana, who reported it
    c.post(f"/api/support/k12/articles/{art.id}/comments", json={"name": "Dana", "email": "dana@example.com", "body": "Is this still right?"})
    c.patch(f"/api/work/issues/{it['id']}", json={"status": "done"})
    assert _titles(c)[0] == "Dana commented on Refunds"
    c.post("/api/notices/seen", json={"ids": [got["notices"][0]["id"]]})
    assert c.get("/api/notices").json()["unseen"] == 4
    c.post("/api/notices/seen", json={})
    assert c.get("/api/notices").json()["unseen"] == 0
    who["user"] = ana
    assert _titles(c) == ["KB-1 is done: Fix refunds"]
