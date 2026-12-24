from tests.conftest import make_user, needs_db

pytestmark = needs_db


def test_login_ok_sets_cookie(client, db):
    make_user(db, "c@ttu.edu", "manager", password="longenough1")
    r = client.post("/api/login", json={"email": "C@ttu.edu", "password": "longenough1"})
    assert r.status_code == 200 and r.json() == {"name": "Ceasar", "role": "manager"}
    assert client.get("/api/me").json()["email"] == "c@ttu.edu"


def test_login_wrong_password(client, db):
    make_user(db, "c@ttu.edu", "manager", password="longenough1")
    assert client.post("/api/login", json={"email": "c@ttu.edu", "password": "nope"}).status_code == 401


def test_invited_user_cannot_log_in(client, db):
    make_user(db, "s@ttu.edu", "sa")  # no password yet
    assert client.post("/api/login", json={"email": "s@ttu.edu", "password": "anything12"}).status_code == 401


def test_me_requires_login(client):
    assert client.get("/api/me").status_code == 401


def test_logout_ends_session(client, db):
    make_user(db, "c@ttu.edu", "manager", password="longenough1")
    client.post("/api/login", json={"email": "c@ttu.edu", "password": "longenough1"})
    assert client.get("/api/me").status_code == 200
    client.post("/api/logout")
    assert client.get("/api/me").status_code == 401


def test_too_many_wrong_passwords_locks(client, db):
    make_user(db, "c@ttu.edu", "manager", password="longenough1")
    for _ in range(8):
        client.post("/api/login", json={"email": "c@ttu.edu", "password": "nope"})
    assert client.post("/api/login", json={"email": "c@ttu.edu", "password": "longenough1"}).status_code == 429


def test_health(client):
    assert client.get("/api/health").json() == {"ok": True}
