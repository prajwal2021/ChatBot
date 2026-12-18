"""Activity logs: API calls (secrets blanked), page views and clicks from the browser, whole chat turns; readable only
by the admins named in KB_LOGS_VIEWERS, with filters, one row in full, and CSV."""
from __future__ import annotations

import pytest

from conftest import needs_db


def test_redact_blanks_secrets_at_any_depth() -> None:
    from app.activity_log import redact

    got = redact({"name": "Ada", "password": "x", "nested": [{"api_key": "k", "token": "t", "ok": 1}], "Authorization": "B"})
    assert got == {"name": "Ada", "password": "[hidden]", "nested": [{"api_key": "[hidden]", "token": "[hidden]", "ok": 1}], "Authorization": "[hidden]"}


@pytest.fixture()
def logs(env, monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app import activity_log as al, main
    from app.db import get_db
    from app.main import app
    from app.models import User
    from app.users import hash_password

    s, bot, _ = env
    S = sessionmaker(s.get_bind(), expire_on_commit=False)
    monkeypatch.setattr(al, "SessionLocal", S)
    monkeypatch.setattr(al, "LOGS_VIEWERS", "Prajwal")
    ada = User(name="Prajwal", password_hash=hash_password("adminpass1"), is_admin=True, role="admin")
    sam = User(name="Sam", password_hash=hash_password("sampass12"), is_admin=True, role="admin")
    s.add_all([ada, sam])
    s.commit()
    main._login_fails.clear()
    app.dependency_overrides[get_db] = lambda: s
    yield s, al, TestClient, app, ada, sam
    app.dependency_overrides.clear()


@needs_db
def test_everything_is_logged_and_only_the_named_admin_reads_it(logs) -> None:
    s, al, TC, app, ada, sam = logs
    me, other = TC(app), TC(app)
    assert me.post("/api/login", json={"name": "Prajwal", "password": "adminpass1"}).status_code == 200
    assert other.post("/api/login", json={"name": "Sam", "password": "sampass12"}).status_code == 200

    # an API call with a body: logged with its status and time, the password blanked
    other.post("/api/me/password", json={"current": "sampass12", "new": "sampass12"})   # 400: same password
    other.get("/api/chatbots")
    # page views and clicks from the browser (sent as text, like a beacon)
    r = other.post("/api/logs/events", content='{"session": "tab-1", "events": ['
                   '{"kind": "page", "path": "/personal/7?chat=3", "title": "Handbook"},'
                   '{"kind": "click", "path": "/personal/7", "text": "  New   chat ", "el": "button"},'
                   '{"kind": "bogus"}]}', headers={"Content-Type": "text/plain"})
    assert r.json() == {"ok": True, "saved": 2}
    # a whole chat turn
    al.record_chat(user_id=sam.id, user_name="Sam", project_id=7, chat_id=3, where="Personal KB · Handbook", question="How many leave days?",
                   answer="Staff get **12 days** [1].", ms=2300, citations=[{"n": 1, "title": "Leave policy"}], model="claude-sonnet-5-5")

    # Sam is an admin but not named: Logs don't exist for him
    assert other.get("/api/logs").status_code == 404 and other.get("/api/logs/export").status_code == 404
    assert other.get("/api/me").json()["logs"] is False and me.get("/api/me").json()["logs"] is True

    allrows = me.get("/api/logs?user=%d&size=200" % sam.id).json()
    kinds = [x["kind"] for x in allrows["items"]]
    assert {"api", "page", "click", "chat"} <= set(kinds)
    assert allrows["facets"]["kinds"]["chat"] == 1 and any(p["name"] == "Sam" for p in allrows["facets"]["people"])
    pw = next(x for x in allrows["items"] if x["kind"] == "api" and x["path"] == "/api/me/password")
    assert pw["status"] == 400 and pw["method"] == "POST" and pw["ms"] is not None
    full = me.get(f"/api/logs/{pw['id']}").json()
    assert full["detail"]["body"] == {"current": "[hidden]", "new": "[hidden]"}                       # never the password
    login = me.get("/api/logs?path=/api/login").json()["items"]
    assert login == []                                                                                 # not signed in yet when it ran
    click = next(x for x in allrows["items"] if x["kind"] == "click")
    assert click["summary"] == "Clicked “New chat”" and click["session"] == "tab-1" and click["project_id"] == 7
    page = next(x for x in allrows["items"] if x["kind"] == "page")
    assert page["chat_id"] == 3 and page["summary"] == "Opened Personal KB · project 7 · chat 3"
    with al.SessionLocal() as db2:
        assert al.page_label(db2, "/k12/servicenow/publish") == "TTU K-12 · Release" and al.page_label(db2, "/logs?kind=chat") == "Logs"
    assert me.get("/api/logs?range=1h&method=changes&user=%d" % sam.id).json()["total"] >= 3       # no GETs, but pages, clicks, the POST

    # filters: kind, text anywhere (the answer included), errors, session, chat; one row in full
    chats = me.get("/api/logs?kind=chat&q=12 days").json()["items"]
    assert len(chats) == 1 and chats[0]["preview"].startswith("Staff get")
    turn = me.get(f"/api/logs/{chats[0]['id']}").json()
    assert turn["detail"]["question"] == "How many leave days?" and turn["detail"]["model"] == "claude-sonnet-5-5" and turn["ms"] == 2300
    assert [x["path"] for x in me.get("/api/logs?status=error&user=%d" % sam.id).json()["items"]] == ["/api/me/password"]
    assert {x["kind"] for x in me.get("/api/logs?session=tab-1").json()["items"]} == {"page", "click"}
    assert {x["kind"] for x in me.get("/api/logs?chat=3").json()["items"]} == {"page", "chat"}
    assert me.get("/api/logs?since=not-a-date").status_code == 400
    # reading the logs is not itself logged
    assert me.get("/api/logs?path=/api/logs").json()["items"] == []

    csv = me.get("/api/logs/export?kind=chat")
    assert csv.headers["content-type"].startswith("text/csv") and "How many leave days?" in csv.text and "attachment" in csv.headers["content-disposition"]

    # old rows go
    from datetime import timedelta
    from app.models import now
    old = al.ActivityLog(kind="page", user_id=sam.id, at=now() - timedelta(days=al.LOGS_DAYS + 1))
    s.add(old)
    s.commit()
    assert al.purge() == 1
