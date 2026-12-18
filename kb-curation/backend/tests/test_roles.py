"""Roles: a KB owner runs only their knowledge bases (plus Personal KB, if on); an admin-set password must be changed
first; "forgot password" tells the admins without saying who has an account."""
from __future__ import annotations

import pytest

from conftest import needs_db


@pytest.fixture()
def app_on(env):
    """The real app on the test session, real sign-in (no current_user override), plus an admin Ada and a second KB."""
    from fastapi.testclient import TestClient

    from app import main
    from app.db import get_db
    from app.main import app
    from app.models import Chatbot, User
    from app.users import hash_password

    s, bot, _ = env
    other = Chatbot(key="online", name="TTU Online", description="")
    ada = User(name="Ada", password_hash=hash_password("adminpass1"), is_admin=True, role="admin")
    s.add_all([other, ada])
    s.commit()
    main._login_fails.clear()
    app.dependency_overrides[get_db] = lambda: s
    yield s, bot, other, ada, TestClient
    app.dependency_overrides.clear()
    main._login_fails.clear()


def sign_in(TestClient, name: str, password: str):
    from app.main import app

    c = TestClient(app)
    r = c.post("/api/login", json={"name": name, "password": password})
    assert r.status_code == 200, r.text
    return c, r.json()


@needs_db
def test_kb_owner_sees_only_their_kb_and_personal_kb(app_on) -> None:
    from app.models import User

    s, bot, other, ada, TC = app_on
    admin, _ = sign_in(TC, "Ada", "adminpass1")
    r = admin.post("/api/admin/users", json={"name": "Ryan", "email": "Ryan@TTU.edu", "password": "password", "role": "kb_owner",
                                             "kb_ids": [bot.id], "cat_ids": [], "personal_kb": True, "pk_can_create": True,
                                             "team_role": "member"})
    assert r.status_code == 200, r.text
    u = r.json()
    assert u["role"] == "kb_owner" and u["is_admin"] is False and u["email"] == "ryan@ttu.edu"
    assert u["team_role"] is None and u["must_change_password"] is True        # a KB owner is never on the dev team

    # signs in with the email; the admin's starting password must be replaced before anything else opens
    ryan, login = sign_in(TC, "ryan@ttu.edu", "password")
    assert login["must_change_password"] is True
    assert ryan.get("/api/chatbots").status_code == 403
    assert ryan.get("/api/me").json()["must_change_password"] is True
    assert ryan.post("/api/me/password", json={"current": "password", "new": "password"}).status_code == 400
    assert ryan.post("/api/me/password", json={"current": "password", "new": "ryans-own-pw"}).status_code == 200

    me = ryan.get("/api/me").json()
    assert me["role"] == "kb_owner" and me["orbit"] is False and me["personal_kb"] is True and me["must_change_password"] is False
    assert me["owns"] == ["k12"] and me["kbs"] == [{"key": "k12", "name": "TTU K-12", "whole": True}]
    assert [b["key"] for b in ryan.get("/api/chatbots").json()] == ["k12"]

    # their KB, end to end: releases open to them
    assert ryan.get("/api/chatbots/k12/servicenow/versions").status_code == 200
    assert ryan.get("/api/chatbots/k12/servicenow/overview").json()["releases"] is True
    # nothing else: another KB, Orbit & Worklog, Team KB, users
    assert ryan.get("/api/chatbots/online/servicenow/overview").status_code == 404
    assert ryan.get("/api/work/projects").status_code == 403
    assert ryan.get("/api/personal/team/people").status_code == 403
    assert ryan.get("/api/admin/users").status_code == 403
    assert ryan.get("/api/search?q=anything").json().get("work", []) == []
    # Personal KB stays open
    assert ryan.get("/api/personal/projects").status_code == 200

    # a plain member with the same KB reviews it but does not release it, and keeps Orbit
    kim = admin.post("/api/admin/users", json={"name": "Kim", "password": "startpass1", "kb_ids": [bot.id]}).json()
    assert kim["role"] == "member"
    s.get(User, kim["id"]).must_change_password = False
    s.commit()
    kc, _ = sign_in(TC, "Kim", "startpass1")
    assert kc.get("/api/chatbots/k12/servicenow/versions").status_code == 403
    assert kc.get("/api/me").json()["orbit"] is True

    # turning Ryan into a member gives Orbit back; into admin, every KB
    assert admin.patch(f"/api/admin/users/{u['id']}", json={"role": "member"}).json()["role"] == "member"
    assert ryan.get("/api/me").json()["orbit"] is True
    assert admin.patch(f"/api/admin/users/{u['id']}", json={"role": "admin"}).json()["is_admin"] is True
    assert ryan.get("/api/me").json()["owns"] == ["k12", "online"]
    # an admin can't demote themselves through role either
    assert admin.patch(f"/api/admin/users/{ada.id}", json={"role": "kb_owner"}).status_code == 400


@needs_db
def test_admin_reset_forces_a_new_password(app_on) -> None:
    from app.models import User

    s, bot, _, ada, TC = app_on
    admin, _ = sign_in(TC, "Ada", "adminpass1")
    uid = admin.post("/api/admin/users", json={"name": "Lee", "password": "startpass1", "kb_ids": [bot.id]}).json()["id"]
    s.get(User, uid).must_change_password = False
    s.commit()
    assert admin.patch(f"/api/admin/users/{uid}", json={"password": "temporary1"}).status_code == 200
    lee, login = sign_in(TC, "Lee", "temporary1")
    assert login["must_change_password"] is True and lee.get("/api/chatbots").status_code == 403
    assert lee.post("/api/logout", json={}).status_code == 200


@needs_db
def test_email_must_be_unique_and_valid(app_on) -> None:
    _, _, _, _, TC = app_on
    admin, _ = sign_in(TC, "Ada", "adminpass1")
    assert admin.post("/api/admin/users", json={"name": "A1", "email": "x@ttu.edu", "password": "startpass1"}).status_code == 200
    assert admin.post("/api/admin/users", json={"name": "A2", "email": "X@ttu.edu", "password": "startpass1"}).status_code == 400
    assert admin.post("/api/admin/users", json={"name": "A3", "email": "not-an-email", "password": "startpass1"}).status_code == 400


@needs_db
def test_forgot_password_tells_admins_and_reveals_nothing(app_on) -> None:
    from sqlalchemy import select

    from app.main import app
    from app.notice_models import Notice

    s, bot, _, ada, TC = app_on
    admin, _ = sign_in(TC, "Ada", "adminpass1")
    admin.post("/api/admin/users", json={"name": "Ryan", "email": "ryan@ttu.edu", "password": "password", "role": "kb_owner", "kb_ids": [bot.id]})
    c = TC(app)
    known = c.post("/api/password-help", json={"name": "ryan@ttu.edu"})
    unknown = c.post("/api/password-help", json={"name": "nobody@ttu.edu"})
    assert known.status_code == unknown.status_code == 200 and known.json() == unknown.json()
    (n,) = s.scalars(select(Notice).where(Notice.kind == "password_help")).all()
    assert n.user_id == ada.id and n.title == "Ryan forgot their password" and n.href.endswith("/users?open=" + str(n.href.split("=")[-1]))
    c.post("/api/password-help", json={"name": "ryan@ttu.edu"})                  # once a day per person
    assert len(s.scalars(select(Notice).where(Notice.kind == "password_help")).all()) == 1


@needs_db
def test_view_only_reads_every_kb_but_changes_nothing(app_on) -> None:
    from app.models import User

    s, bot, other, ada, TC = app_on
    admin, _ = sign_in(TC, "Ada", "adminpass1")
    r = admin.post("/api/admin/users", json={"name": "Vic", "password": "startpass1", "kb_ids": [bot.id, other.id],
                                             "kb_view_only": True, "agentscope": True, "team_role": "member"})
    assert r.status_code == 200 and r.json()["kb_view_only"] is True and r.json()["agentscope"] is True
    s.get(User, r.json()["id"]).must_change_password = False
    s.commit()
    vic, _ = sign_in(TC, "Vic", "startpass1")
    me = vic.get("/api/me").json()
    assert me["kb_view_only"] and me["agentscope"] and me["orbit"] and me["team_role"] == "member" and me["owns"] == []
    assert sorted(k["key"] for k in me["kbs"]) == ["k12", "online"]

    # reads, releases included
    assert vic.get("/api/chatbots/k12/servicenow/overview").status_code == 200
    assert vic.get("/api/chatbots/k12/servicenow/overview").json()["releases"] is True
    assert vic.get("/api/chatbots/k12/servicenow/versions").status_code == 200
    # no change anywhere in KB Curation
    for method, path in [("post", "/api/chatbots/k12/servicenow/publish"), ("post", "/api/chatbots/k12/servicenow/articles"),
                         ("patch", "/api/servicenow/articles/1"), ("post", "/api/servicenow/articles/1/approve"),
                         ("post", "/api/chatbots/k12/chatbot/publish"), ("put", "/api/chatbots/k12/support"),
                         ("post", "/api/chatbots/k12/feedback/1/reply"), ("post", "/api/signal/topics/1/draft")]:
        r = getattr(vic, method)(path, json={})
        assert r.status_code == 403 and r.json()["detail"] == "Your account can view knowledge bases but not change them.", (path, r.text)
    # everything else stays open
    assert vic.get("/api/work/projects").status_code == 200
    assert vic.get("/api/personal/team/people").status_code == 200
    assert vic.post("/api/me/password", json={"current": "startpass1", "new": "vics-own-pw1"}).status_code == 200

    # admins and KB owners never become view-only
    assert admin.patch(f"/api/admin/users/{me['id']}", json={"role": "kb_owner"}).json()["kb_view_only"] is False
