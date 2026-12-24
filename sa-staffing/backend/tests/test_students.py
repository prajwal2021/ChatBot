from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from threading import Barrier, BrokenBarrierError

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import main
from app.free import CENTRAL
from app.models import Alert, FreeHours, PostedFree, Schedule, Shift, User, now as utc_now
from app.schedule import cut
from tests.conftest import make_user, needs_db
from tests.test_shifts import GAP, NEXT, THIS, gaps, put_on, sa, sent, spans, week  # noqa: F401 - fixtures used below

pytestmark = needs_db


# ── Ceasar's student list ─────────────────────────────────────────────────────
def test_add_and_list_student(manager_client):
    r = manager_client.post("/api/students", json={"name": "Maria Lopez", "email": "Maria@TTU.edu", "phone": "(806) 555-0101"})
    assert r.status_code == 200 and r.json()["status"] == "invited"
    assert [s["email"] for s in manager_client.get("/api/students").json()] == ["maria@ttu.edu"]


def test_list_shows_hours_next_week(manager_client, db, monkeypatch):
    monkeypatch.setattr("app.free.this_monday", lambda: date(2026, 12, 14))
    u = make_user(db, "m@ttu.edu", "sa", name="Maria")
    assert manager_client.get("/api/students").json()[0]["hours_next_week"] is None
    db.add(Schedule(week="2026-12-21"))
    db.add_all([Shift(week="2026-12-21", slot=s, user_id=u.id) for s in range(5)])
    db.commit()
    assert manager_client.get("/api/students").json()[0]["hours_next_week"] == 2.5


def test_list_is_sorted_and_shows_status(manager_client, db):
    make_user(db, "z@ttu.edu", "sa", name="Zoe Adams", password="longenough1")
    make_user(db, "a@ttu.edu", "sa", name="Ana Cruz")
    rows = manager_client.get("/api/students").json()
    assert [(s["name"], s["status"]) for s in rows] == [("Ana Cruz", "invited"), ("Zoe Adams", "signed_up")]  # Ceasar not listed


def test_list_shows_different_weeks_from_this_week_on(manager_client, db, monkeypatch):
    monkeypatch.setattr("app.free.this_monday", lambda: date(2026, 12, 14))
    maria = make_user(db, "maria@ttu.edu", "sa", name="Maria", password="longenough1")
    zoe = make_user(db, "zoe@ttu.edu", "sa", name="Zoe", password="longenough1")
    make_user(db, "ana@ttu.edu", "sa", name="Ana")  # invited: no free hours at all
    rows = [(maria, "2026-12-07", "past"), (maria, "2026-12-21", None), (maria, "2026-12-14", "out of town"),
            (maria, "normal", None), (zoe, "normal", None)]
    db.add_all([FreeHours(user_id=u.id, week=week, slots="0" * 90, note=note) for u, week, note in rows])
    db.commit()
    changes = {s["name"]: [{"week": c["week"], "note": c["note"]} for c in s["changes"]]
               for s in manager_client.get("/api/students").json()}
    assert changes == {"Ana": [], "Zoe": [], "Maria": [{"week": "2026-12-14", "note": "out of town"},
                                                       {"week": "2026-12-21", "note": None}]}


ALL, NONE = "1" * 90, "0" * 90


def test_list_shows_free_hours(manager_client, db, monkeypatch):
    monkeypatch.setattr("app.free.this_monday", lambda: date(2026, 12, 14))
    maria = make_user(db, "maria@ttu.edu", "sa", name="Maria", password="longenough1")
    make_user(db, "ana@ttu.edu", "sa", name="Ana", password="longenough1")  # never set a normal week
    db.add_all([FreeHours(user_id=maria.id, week="normal", slots=ALL),
                FreeHours(user_id=maria.id, week="2026-12-21", slots="0" * 18 + "-" * 72, note="sick Monday")])
    db.commit()
    rows = {s["name"]: s for s in manager_client.get("/api/students").json()}
    assert rows["Ana"]["normal"] == NONE and rows["Maria"]["normal"] == ALL
    assert rows["Maria"]["changes"] == [{"week": "2026-12-21", "note": "sick Monday", "slots": "0" * 18 + "1" * 72, "posted": False}]


def test_list_posted_week_uses_frozen_hours(manager_client, db, monkeypatch):
    monkeypatch.setattr("app.free.this_monday", lambda: date(2026, 12, 14))
    maria = make_user(db, "maria@ttu.edu", "sa", name="Maria", password="longenough1")
    frozen = "1" * 18 + "0" * 72
    db.add_all([FreeHours(user_id=maria.id, week="normal", slots=NONE),  # changed after the publish
                FreeHours(user_id=maria.id, week="2026-12-21", slots="-" * 90, note="same"),
                Schedule(week="2026-12-21", published_at=utc_now())])
    db.commit()
    db.add(PostedFree(week="2026-12-21", user_id=maria.id, slots=frozen))
    db.commit()
    [c] = manager_client.get("/api/students").json()[0]["changes"]
    assert c["slots"] == frozen and c["posted"] is True


def test_add_without_phone(manager_client):
    for i, phone in enumerate((None, "", "  ")):  # left out, empty, blank
        body = {"name": "Ana Cruz", "email": f"ana{i}@ttu.edu"} | ({} if phone is None else {"phone": phone})
        r = manager_client.post("/api/students", json=body)
        assert r.status_code == 200 and r.json()["phone"] is None


def test_add_duplicate_email_any_case(manager_client):
    body = {"name": "M", "email": "maria@ttu.edu", "phone": "8065550101"}
    manager_client.post("/api/students", json=body)
    r = manager_client.post("/api/students", json={**body, "email": "MARIA@ttu.edu"})
    assert r.status_code == 409 and r.json()["detail"] == "That email is already on the list"


def test_add_refuses_bad_phone_name_or_email(manager_client):
    assert manager_client.post("/api/students", json={"name": "M", "email": "m@ttu.edu", "phone": "555-0101"}).status_code == 422
    assert manager_client.post("/api/students", json={"name": "  ", "email": "m@ttu.edu", "phone": "8065550101"}).status_code == 422
    assert manager_client.post("/api/students", json={"name": "M", "email": "not-an-email", "phone": "8065550101"}).status_code == 422
    assert manager_client.get("/api/students").json() == []


def test_sa_cannot_list_or_add_students(client, db):
    make_user(db, "s@ttu.edu", "sa", password="longenough1")
    client.post("/api/login", json={"email": "s@ttu.edu", "password": "longenough1"})
    assert client.get("/api/students").status_code == 403
    assert client.post("/api/students", json={"name": "X", "email": "x@ttu.edu", "phone": "8065550101"}).status_code == 403


def test_students_need_sign_in(client):
    assert client.get("/api/students").status_code == 401


# ── sign-up ───────────────────────────────────────────────────────────────────
SIGNUP = {"name": "Maria Lopez", "email": "maria@ttu.edu", "phone": "806 555 0199", "password": "longenough1"}


def test_signup_invited_email(client, db):
    make_user(db, "maria@ttu.edu", "sa", name="Maria")
    assert client.post("/api/signup", json=SIGNUP).json() == {"name": "Maria Lopez", "role": "sa"}
    assert client.get("/api/me").json()["email"] == "maria@ttu.edu"  # signed in straight away
    db.expire_all()
    u = db.scalar(select(User).where(User.email == "maria@ttu.edu"))
    assert (u.name, u.phone) == ("Maria Lopez", "8065550199") and u.signed_up_at is not None


def test_signup_matching_phone_in_any_format(client, db):
    make_user(db, "maria@ttu.edu", "sa", phone="8065550199")
    assert client.post("/api/signup", json={**SIGNUP, "phone": "(806) 555-0199"}).status_code == 200


def test_signup_phone_must_match_ceasars(client, db):
    make_user(db, "maria@ttu.edu", "sa", phone="8065550100")
    r = client.post("/api/signup", json=SIGNUP)
    assert r.status_code == 422
    assert r.json()["detail"] == "This phone number doesn't match the one Ceasar has for you. Check it, or ask him to fix it."
    assert client.post("/api/login", json={"email": "maria@ttu.edu", "password": "longenough1"}).status_code == 401  # nothing saved


def test_signup_needs_phone(client, db):
    make_user(db, "maria@ttu.edu", "sa")
    assert client.post("/api/signup", json={**SIGNUP, "phone": ""}).status_code == 422


def test_signup_unknown_email(client):
    r = client.post("/api/signup", json=SIGNUP)
    assert r.status_code == 403 and r.json()["detail"] == "Ceasar hasn't added this email yet. Ask him to add you."


def test_signup_twice_keeps_first_password(client, db):
    make_user(db, "maria@ttu.edu", "sa")
    client.post("/api/signup", json=SIGNUP)
    r = client.post("/api/signup", json={**SIGNUP, "password": "otherpass99"})
    assert r.status_code == 409 and r.json()["detail"] == "This email already has an account. Sign in instead."
    assert client.post("/api/login", json={"email": "maria@ttu.edu", "password": "longenough1"}).status_code == 200


def test_signup_refuses_short_password_and_bad_phone(client, db):
    make_user(db, "maria@ttu.edu", "sa")
    assert client.post("/api/signup", json={**SIGNUP, "password": "short"}).status_code == 422
    assert client.post("/api/signup", json={**SIGNUP, "phone": "555-0101"}).status_code == 422
    assert client.post("/api/login", json={"email": "maria@ttu.edu", "password": "short"}).status_code == 401  # nothing saved


def test_signup_cannot_claim_manager(client, db):
    make_user(db, "c@ttu.edu", "manager", password="longenough1")
    assert client.post("/api/signup", json={**SIGNUP, "email": "c@ttu.edu"}).status_code == 403


# ── Ceasar fixes a student's details ──────────────────────────────────────────
def add(client, **kw):
    return client.post("/api/students", json={"name": "Maria Lopz", "email": "maria@ttu.edu"} | kw).json()["id"]


def test_edit_fixes_name_email_phone(manager_client):
    sid = add(manager_client, phone="8065550100")
    r = manager_client.patch(f"/api/students/{sid}", json={"name": "Maria Lopez", "email": "Maria.Lopez@ttu.edu", "phone": "(806) 555-0199"})
    assert r.status_code == 200
    assert {k: r.json()[k] for k in ("name", "email", "phone")} == {"name": "Maria Lopez", "email": "maria.lopez@ttu.edu", "phone": "8065550199"}


def test_edit_only_changes_fields_sent(manager_client):
    sid = add(manager_client, phone="8065550100")
    r = manager_client.patch(f"/api/students/{sid}", json={"name": "Maria Lopez"})
    assert (r.json()["email"], r.json()["phone"]) == ("maria@ttu.edu", "8065550100")


def test_edit_can_clear_phone(manager_client):
    sid = add(manager_client, phone="8065550100")
    assert manager_client.patch(f"/api/students/{sid}", json={"phone": ""}).json()["phone"] is None


def test_edit_to_taken_email(manager_client):
    add(manager_client, email="ana@ttu.edu")
    sid = add(manager_client)
    r = manager_client.patch(f"/api/students/{sid}", json={"email": "ANA@ttu.edu"})
    assert r.status_code == 409 and r.json()["detail"] == "That email is already on the list"


def test_edit_refuses_bad_values(manager_client):
    sid = add(manager_client)
    for body in ({"name": " "}, {"email": "nope"}, {"phone": "555-0101"}, {"name": None}, {"email": None}):
        assert manager_client.patch(f"/api/students/{sid}", json=body).status_code == 422
    assert manager_client.get("/api/students").json()[0]["name"] == "Maria Lopz"  # unchanged


def test_edit_unknown_or_manager_is_404(manager_client, db):
    assert manager_client.patch("/api/students/9999", json={"name": "X"}).status_code == 404
    ceasar = db.scalar(select(User.id).where(User.role == "manager"))
    assert manager_client.patch(f"/api/students/{ceasar}", json={"name": "X"}).status_code == 404


def test_sa_cannot_edit(client, db):
    me = make_user(db, "s@ttu.edu", "sa", password="longenough1")
    client.post("/api/login", json={"email": "s@ttu.edu", "password": "longenough1"})
    assert client.patch(f"/api/students/{me.id}", json={"name": "X"}).status_code == 403


def test_fixed_phone_lets_student_sign_up(manager_client):
    sid = add(manager_client, phone="8065550100")  # Ceasar's typo
    manager_client.patch(f"/api/students/{sid}", json={"phone": "8065550199"})
    manager_client.post("/api/logout")
    assert manager_client.post("/api/signup", json=SIGNUP).status_code == 200


def test_two_signups_at_the_same_moment_only_one_wins(client, db, monkeypatch):
    from app import main

    make_user(db, "maria@ttu.edu", "sa")
    both_in, real = Barrier(2), main.hash_password

    def slow_hash(pw: str) -> str:
        try:
            both_in.wait(2)  # hold the first request here so the second can catch up, if nothing stops it
        except BrokenBarrierError:
            pass
        return real(pw)

    monkeypatch.setattr(main, "hash_password", slow_hash)
    with ThreadPoolExecutor(2) as pool:
        codes = pool.map(lambda pw: client.post("/api/signup", json={**SIGNUP, "password": pw}).status_code,
                         ["firstpass11", "secondpass22"])
    assert sorted(codes) == [200, 409]


# ── removing and restoring a student ──────────────────────────────────────────
@pytest.fixture()
def tuesday(monkeypatch):
    """Tuesday Dec 15, 10:00 AM in Texas; this week started Monday Dec 14."""
    monkeypatch.setattr("app.models.today", lambda: date(2026, 12, 15))
    monkeypatch.setattr("app.free.this_monday", lambda: date(2026, 12, 14))
    monkeypatch.setattr("app.shifts.now", lambda: datetime(2026, 12, 15, 10, 0, tzinfo=CENTRAL))


REMOVED = "You've been removed from the team. Ask Ceasar if you think this is a mistake."


def login(email: str) -> int:
    """Status of a fresh browser signing in with the test password."""
    return TestClient(main.app).post("/api/login", json={"email": email, "password": "longenough1"}).status_code


def test_remove_now(manager_client, db, tuesday, sent):
    ana, _ = sa(db, "ana")
    bo, _ = sa(db, "bo")
    db.get(User, ana).phone, db.get(User, bo).phone = "8065550111", "8065550112"
    db.commit()
    r = manager_client.post(f"/api/students/{ana}/remove", json={"last_day": None})
    assert r.status_code == 200 and r.json()["removed_on"] == "2026-12-15"
    r = TestClient(main.app).post("/api/login", json={"email": "ana@ttu.edu", "password": "longenough1"})
    assert r.status_code == 403 and r.json()["detail"] == REMOVED  # only told after the right password
    r = TestClient(main.app).post("/api/login", json={"email": "ana@ttu.edu", "password": "wrongpass99"})
    assert r.status_code == 401 and r.json()["detail"] == "Wrong email or password"  # a stranger learns nothing
    nxt = manager_client.get(f"/api/schedule/{NEXT}").json()
    assert [s["id"] for s in nxt["students"]] == [bo]  # not listed, so not drafted either
    assert not db.scalars(select(Shift).where(Shift.user_id == ana)).all()
    manager_client.post(f"/api/schedule/{NEXT}/publish")
    assert [p for p, _ in sent] == ["8065550112"]  # Bo told the week is posted, Ana not


def test_removed_signed_out_now(manager_client, db, tuesday):
    ana, c = sa(db, "ana")
    assert c.get("/api/me").status_code == 200
    manager_client.post(f"/api/students/{ana}/remove", json={})
    assert c.get("/api/me").status_code == 401  # the open browser, on its very next request


def test_remove_after_last_day(manager_client, db, tuesday, monkeypatch):
    ana, c = sa(db, "ana")
    r = manager_client.post(f"/api/students/{ana}/remove", json={"last_day": "2026-12-18"})
    assert r.json()["removed_on"] == "2026-12-19"  # gone from the day after Friday
    assert c.get("/api/me").status_code == 200 and login("ana@ttu.edu") == 200
    r = manager_client.post(f"/api/students/{ana}/remove", json={"last_day": "2026-12-14"})
    assert r.status_code == 422 and r.json()["detail"] == "Pick today or a later day"
    monkeypatch.setattr("app.models.today", lambda: date(2026, 12, 19))
    assert c.get("/api/me").status_code == 401 and login("ana@ttu.edu") == 403  # nothing ran overnight: checked on read


def test_remove_unknown_or_manager_is_404(manager_client, db, tuesday):
    ceasar = db.scalar(select(User.id).where(User.role == "manager"))
    for sid in (9999, ceasar):
        assert manager_client.post(f"/api/students/{sid}/remove", json={}).status_code == 404
        assert manager_client.post(f"/api/students/{sid}/restore").status_code == 404


def test_cut_after_last_day():
    free = "1" * 90
    assert cut(free, THIS, date(2026, 12, 16)) == "1" * 36 + "0" * 54  # gone Wednesday: free Mon and Tue only
    assert cut(free, THIS, None) == free
    assert cut(free, THIS, date(2026, 12, 26)) == free  # leaves in a later week
    assert cut(free, THIS, date(2026, 12, 7)) == "0" * 90  # gone before this week


def test_remove_frees_unstarted_only(manager_client, db, tuesday):
    db.add_all([Schedule(week=THIS, published_at=utc_now()), Schedule(week=NEXT)])
    ana, _ = sa(db, "ana")
    mon, tue_am, tue_pm, thu = range(2, 8), range(20, 26), range(30, 34), range(56, 62)
    put_on(db, THIS, ana, [*mon, *tue_am, *tue_pm, *thu])  # Tue 9:00-12:00 has started, Tue 1:00-3:00 hasn't
    put_on(db, NEXT, ana, range(0, 6))  # a draft week counts too
    assert manager_client.get(f"/api/students/{ana}/frees").json() == {"shifts": 3}
    assert manager_client.get(f"/api/students/{ana}/frees?last_day=2026-12-21").json() == {"shifts": 0}
    manager_client.post(f"/api/students/{ana}/remove", json={})
    db.expire_all()
    left = db.execute(select(Shift.week, Shift.slot).where(Shift.user_id == ana).order_by(Shift.slot)).all()
    assert left == [(THIS, s) for s in [*mon, *tue_am]]  # history and the shift she's on now stay


def test_remove_auto_texts_helpers(manager_client, db, tuesday, sent):
    gaps(db, auto_fill=True)
    db.add(Schedule(week=THIS, published_at=utc_now()))
    db.scalar(select(User).where(User.role == "manager")).phone = "8065550100"
    ana, _ = sa(db, "ana")
    bo, _ = sa(db, "bo")
    db.get(User, ana).phone, db.get(User, bo).phone = "8065550111", "8065550112"
    put_on(db, THIS, ana, range(56, 62))  # Thu 9:00-12:00
    manager_client.post(f"/api/students/{ana}/remove", json={})
    assert [p for p, _ in sent] == ["8065550112"]  # Bo asked to help; not Ceasar (he did it), not Ana
    assert sent[0][1].startswith("Ceasar needs help Thu Dec 17")
    assert not db.scalars(select(Alert)).all()  # no can't-make-it alert: Ceasar did it


def test_pickup_respects_last_day(db, week, monkeypatch):
    monkeypatch.setattr("app.models.today", lambda: date(2026, 12, 14))
    db.execute(Shift.__table__.delete().where(Shift.week == THIS, Shift.slot.in_(range(20, 26)), Shift.user_id == week[0]))
    db.commit()  # Tue 9:00-12:00 is short too
    ana, ana_c = sa(db, "ana")
    _, bo_c = sa(db, "bo")
    db.get(User, ana).removed_on = date(2026, 12, 15)  # leaving after Monday
    db.commit()
    assert spans(ana_c.get("/api/shifts").json()["weeks"][0]) == [(2, 7)]
    assert spans(bo_c.get("/api/shifts").json()["weeks"][0]) == [(2, 7), (20, 25)]
    assert ana_c.post(f"/api/shifts/{THIS}/pickup", json={"first": 20, "last": 25}).status_code == 409


def test_signup_refused_when_removed(client, db, tuesday):
    u = make_user(db, "maria@ttu.edu", "sa", name="Maria")
    u.removed_on = date(2026, 12, 15)
    db.commit()
    r = client.post("/api/signup", json=SIGNUP)
    assert r.status_code == 403 and r.json()["detail"] == REMOVED
    assert login("maria@ttu.edu") == 401  # no account was made


def test_restore(manager_client, db, tuesday):
    ana, _ = sa(db, "ana")
    manager_client.post(f"/api/students/{ana}/remove", json={})
    r = manager_client.post(f"/api/students/{ana}/restore")
    assert r.status_code == 200 and r.json()["removed_on"] is None
    assert login("ana@ttu.edu") == 200  # same password as before


# ── texting an invite ─────────────────────────────────────────────────────────
def test_text_invite_sends_signup_link(manager_client, sent):
    sid = add(manager_client, name="Maria Lopez", phone="8065550100")
    assert manager_client.post(f"/api/students/{sid}/text-invite").status_code == 200
    assert len(sent) == 1
    phone, body = sent[0]
    assert phone == "8065550100"
    assert body.startswith("Hi Maria, you've been added to TTU SA Staffing. Sign up with maria@ttu.edu")
    assert body.endswith("/signup")


def test_text_invite_needs_phone(manager_client, sent):
    sid = add(manager_client)
    r = manager_client.post(f"/api/students/{sid}/text-invite")
    assert (r.status_code, sent) == (409, [])
    assert "phone" in r.json()["detail"]


def test_text_invite_only_for_invited(manager_client, db, sent):
    make_user(db, "sam@ttu.edu", "sa", password="sam-password-1", phone="8065550101")
    sid = db.scalar(select(User.id).where(User.email == "sam@ttu.edu"))
    assert manager_client.post(f"/api/students/{sid}/text-invite").status_code == 409
    assert sent == []


def test_text_invite_refuses_removed(manager_client, sent):
    sid = add(manager_client, phone="8065550100")
    manager_client.post(f"/api/students/{sid}/remove", json={})
    assert manager_client.post(f"/api/students/{sid}/text-invite").status_code == 409
    assert sent == []


def test_sa_cannot_text_invite(client, db, sent):
    make_user(db, "sam@ttu.edu", "sa", password="sam-password-1", phone="8065550101")
    client.post("/api/login", json={"email": "sam@ttu.edu", "password": "sam-password-1"})
    sid = db.scalar(select(User.id).where(User.email == "sam@ttu.edu"))
    assert client.post(f"/api/students/{sid}/text-invite").status_code == 403
    assert sent == []
