"""Password hashing: one-way, salted, and safe on bad input."""
from app.users import hash_password, verify_password


def test_right_password_matches_wrong_does_not() -> None:
    h = hash_password("correct horse")
    assert h.startswith("scrypt$")
    assert verify_password("correct horse", h)
    assert not verify_password("wrong horse", h)


def test_same_password_gives_different_hashes() -> None:
    # random salt per hash, so equal passwords don't look equal in the database
    assert hash_password("abcdefgh") != hash_password("abcdefgh")


def test_malformed_stored_hash_is_false_not_a_crash() -> None:
    assert verify_password("x", "garbage") is False
    assert verify_password("x", "scrypt$zz$zz") is False


from conftest import needs_db  # noqa: E402


@needs_db
def test_personal_kb_switches_and_password_reset(env) -> None:
    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from app.db import get_db
    from app.main import app
    from app.models import LoginSession, User, now
    from app.users import current_user

    s = env[0]
    ada = User(name="Ada", password_hash=hash_password("adminpass1"), is_admin=True)
    s.add(ada)
    s.commit()
    who = {"u": ada}
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: who["u"]
    c = TestClient(app)
    try:
        r = c.post("/api/admin/users", json={"name": "Kim", "password": "startpass1", "personal_kb": False})
        assert r.status_code == 200 and r.json()["personal_kb"] is False and r.json()["pk_can_create"] is True
        kid = r.json()["id"]
        r = c.patch(f"/api/admin/users/{kid}", json={"pk_can_create": False})
        assert r.json()["pk_can_create"] is False and r.json()["personal_kb"] is False
        kim = s.get(User, kid)
        s.add(LoginSession(token_hash="k" * 64, user_id=kid, expires_at=now()))
        s.commit()
        assert c.patch(f"/api/admin/users/{kid}", json={"password": "short"}).status_code == 400
        assert verify_password("startpass1", kim.password_hash)                # nothing changed
        assert c.patch(f"/api/admin/users/{kid}", json={"password": "longenough1"}).status_code == 200
        s.refresh(kim)
        assert verify_password("longenough1", kim.password_hash)
        assert list(s.scalars(select(LoginSession).where(LoginSession.user_id == kid))) == []   # signed out everywhere
        assert c.patch(f"/api/admin/users/{ada.id}", json={"password": "longenough1"}).status_code == 400

        me = c.get("/api/me").json()                                           # an admin: both on, not Personal-KB-only
        assert me["is_admin"] and me["personal_kb"] is True and me["pk_can_create"] is True and me["pk_only"] is False
        lee = User(name="Lee", password_hash="x")
        s.add(lee)
        s.commit()
        who["u"] = lee                                                         # no curation access: Personal KB only
        assert c.get("/api/me").json()["pk_only"] is True
        who["u"] = kim                                                         # Personal KB off: not Personal-KB-only either
        me = c.get("/api/me").json()
        assert me["personal_kb"] is False and me["pk_can_create"] is False and me["pk_only"] is False
    finally:
        app.dependency_overrides.clear()


@needs_db
def test_team_role_is_set_kept_and_cleared(env) -> None:
    """team_role: member | manager | None. Only changed when sent; Personal KB off (and not admin) clears it."""
    from fastapi.testclient import TestClient

    from app.db import get_db
    from app.main import app
    from app.models import User
    from app.users import current_user

    s = env[0]
    ada = User(name="Ada", password_hash=hash_password("adminpass1"), is_admin=True)
    s.add(ada)
    s.commit()
    who = {"u": ada}
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: who["u"]
    c = TestClient(app)
    try:
        r = c.post("/api/admin/users", json={"name": "Kim", "password": "startpass1", "team_role": "member"})
        assert r.json()["team_role"] == "member"
        kid = r.json()["id"]
        assert c.post("/api/admin/users", json={"name": "Bo", "password": "startpass1", "team_role": "boss"}).status_code == 422
        assert c.patch(f"/api/admin/users/{kid}", json={"team_role": "manager"}).json()["team_role"] == "manager"
        assert c.patch(f"/api/admin/users/{kid}", json={"pk_can_create": False}).json()["team_role"] == "manager"   # not sent: kept
        assert c.patch(f"/api/admin/users/{kid}", json={"team_role": None}).json()["team_role"] is None              # sent as null: cleared
        c.patch(f"/api/admin/users/{kid}", json={"team_role": "member"})
        assert c.patch(f"/api/admin/users/{kid}", json={"personal_kb": False}).json()["team_role"] is None          # Personal KB off clears it
        r = c.post("/api/admin/users", json={"name": "Lo", "password": "startpass1", "personal_kb": False, "team_role": "member"})
        assert r.json()["team_role"] is None
        r = c.post("/api/admin/users", json={"name": "Al", "password": "startpass1", "is_admin": True, "personal_kb": False, "team_role": "manager"})
        assert r.json()["team_role"] == "manager"                                                                   # admins always have Personal KB
        who["u"] = s.get(User, r.json()["id"])
        assert c.get("/api/me").json()["team_role"] == "manager"
    finally:
        app.dependency_overrides.clear()
