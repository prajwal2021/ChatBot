"""Forgot password: a 6-digit code by text, then a new password."""
import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import main
from app.models import now as utc_now
from tests.conftest import make_user, needs_db
from tests.test_shifts import sent  # noqa: F401 - fixture

pytestmark = needs_db
BAD = "That code didn't work. Ask for a new one."


@pytest.fixture()
def maria(db):
    return make_user(db, "maria@ttu.edu", "sa", password="longenough1", name="Maria", phone="8065550101")


def forgot(client, email: str = "maria@ttu.edu") -> None:
    assert client.post("/api/forgot", json={"email": email}).json() == {"ok": True}


def code_in(sent) -> str:
    """The code in the latest text."""
    return re.fullmatch(r"Your SA Staffing code is (\d{6})\. It expires in 10 minutes\.", sent[-1][1]).group(1)


def reset(client, code: str, password: str = "brandnewpass1"):
    return client.post("/api/reset", json={"email": "maria@ttu.edu", "code": code, "password": password})


def login(email: str, password: str) -> int:
    return TestClient(main.app).post("/api/login", json={"email": email, "password": password}).status_code


def test_forgot_texts_code(client, maria, sent):
    forgot(client, "  Maria@TTU.edu ")
    assert len(sent) == 1 and sent[0][0] == "8065550101"
    code_in(sent)  # exactly the agreed wording


def test_forgot_same_answer(client, db, maria, sent):
    make_user(db, "ana@ttu.edu", "sa", name="Ana", phone="8065550102")  # invited, never signed up
    bo = make_user(db, "bo@ttu.edu", "sa", password="longenough1", name="Bo", phone="8065550103")
    bo.removed_on = date(2020, 1, 1)
    db.commit()
    make_user(db, "cy@ttu.edu", "sa", password="longenough1", name="Cy")  # no phone
    for email in ("nobody@ttu.edu", "ana@ttu.edu", "bo@ttu.edu", "cy@ttu.edu"):
        forgot(client, email)
    assert sent == []
    for _ in range(4):  # the 4th within the hour gets the same answer, and no text
        forgot(client)
    assert len(sent) == 3


def test_reset_signs_in_and_signs_out_others(client, maria, sent):
    other = TestClient(main.app)
    assert other.post("/api/login", json={"email": "maria@ttu.edu", "password": "longenough1"}).status_code == 200
    forgot(client)
    r = reset(client, code_in(sent))
    assert r.status_code == 200 and r.json() == {"name": "Maria", "role": "sa"}
    assert client.get("/api/me").status_code == 200  # signed in by the reset
    assert other.get("/api/me").status_code == 401  # whoever had the old password is out
    assert login("maria@ttu.edu", "longenough1") == 401 and login("maria@ttu.edu", "brandnewpass1") == 200


def test_code_once_and_expiry(client, maria, sent, monkeypatch):
    forgot(client)
    code = code_in(sent)
    assert reset(client, code).status_code == 200
    r = reset(client, code, "anotherpass22")
    assert r.status_code == 400 and r.json()["detail"] == BAD
    forgot(client)
    monkeypatch.setattr("app.main.now", lambda: utc_now() + timedelta(minutes=11))
    r = reset(client, code_in(sent))
    assert r.status_code == 400 and r.json()["detail"] == BAD


def test_code_dies_after_five_tries(client, maria, sent):
    forgot(client)
    code = code_in(sent)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert reset(client, wrong).status_code == 400
    r = reset(client, code)  # right, but too late
    assert r.status_code == 400 and r.json()["detail"] == BAD


def test_new_code_kills_old(client, maria, sent):
    forgot(client)
    first = code_in(sent)
    forgot(client)
    assert reset(client, first).status_code == 400
    assert reset(client, code_in(sent)).status_code == 200


def test_reset_short_password(client, maria, sent):
    forgot(client)
    r = reset(client, code_in(sent), "short")
    assert r.status_code == 422 and r.json()["detail"] == "Password must be at least 10 characters"
    assert reset(client, code_in(sent)).status_code == 200  # the code wasn't used up
