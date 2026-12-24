from datetime import date

import pytest
from sqlalchemy import select

from app.models import FreeHours, User
from tests.conftest import make_user, needs_db

pytestmark = needs_db

ALL_BUSY, MON_MORNING = "0" * 90, "1" * 8 + "0" * 82


@pytest.fixture()
def sa_client(client, db, monkeypatch):
    """The app, signed in as the student Maria, in the week of Monday Dec 7, 2026."""
    monkeypatch.setattr("app.free.this_monday", lambda: date(2026, 12, 7))
    make_user(db, "maria@ttu.edu", "sa", password="longenough1", name="Maria")
    client.post("/api/login", json={"email": "maria@ttu.edu", "password": "longenough1"})
    return client


def test_starts_all_busy(sa_client):
    assert sa_client.get("/api/free").json() == {"this_week": "2026-12-07", "normal": ALL_BUSY, "weeks": [],
                                                 "posted": [], "has_posted_shifts": False}


def test_save_normal_twice_updates(sa_client, db):
    sa_client.put("/api/free/normal", json={"slots": ALL_BUSY})
    r = sa_client.put("/api/free/normal", json={"slots": MON_MORNING})
    assert r.json() == {"week": "normal", "slots": MON_MORNING, "note": None}
    assert sa_client.get("/api/free").json()["normal"] == MON_MORNING
    assert len(db.scalars(select(FreeHours)).all()) == 1


def test_different_week_with_note_then_remove(sa_client):
    r = sa_client.put("/api/free/2026-12-14", json={"slots": ALL_BUSY, "note": "  out of town "})
    assert r.json() == {"week": "2026-12-14", "slots": ALL_BUSY, "note": "out of town"}
    assert sa_client.get("/api/free").json()["weeks"] == [r.json()]
    assert sa_client.delete("/api/free/2026-12-14").status_code == 200
    assert sa_client.get("/api/free").json()["weeks"] == []
    assert sa_client.delete("/api/free/2026-12-14").status_code == 404


def test_same_week_twice_updates_even_if_written_differently(sa_client):
    sa_client.put("/api/free/2026-12-14", json={"slots": ALL_BUSY, "note": "sick"})
    sa_client.put("/api/free/20261214", json={"slots": MON_MORNING, "note": " "})  # also a valid ISO date
    assert sa_client.get("/api/free").json()["weeks"] == [{"week": "2026-12-14", "slots": MON_MORNING, "note": None}]


@pytest.mark.parametrize("week,msg", [("2026-12-15", "Pick a Monday"), ("nope", "Pick a Monday"),
                                      ("2026-11-30", "That week has already passed"),
                                      ("2027-12-13", "Pick a week within the next year")])
def test_bad_week(sa_client, week, msg):
    r = sa_client.put(f"/api/free/{week}", json={"slots": ALL_BUSY})
    assert r.status_code == 422 and r.json()["detail"] == msg
    assert sa_client.get("/api/free").json()["weeks"] == []


def test_furthest_week_allowed(sa_client):
    assert sa_client.put("/api/free/2027-12-06", json={"slots": ALL_BUSY}).status_code == 200  # 52 weeks ahead


def test_different_week_stores_only_its_differences(sa_client):
    """"-" = same as the normal week, so changing the normal week leaves the row alone and it still comes out right."""
    marks = "-" * 6 + "0" + "-" * 11 + "1" + "-" * 71  # not free Mon 11:00, free Tue 8:00
    sa_client.put("/api/free/normal", json={"slots": MON_MORNING})
    assert sa_client.put("/api/free/2026-12-14", json={"slots": marks}).json()["slots"] == marks
    sa_client.put("/api/free/normal", json={"slots": "1" * 90})
    assert sa_client.get("/api/free").json()["weeks"][0]["slots"] == marks


def test_normal_week_has_nothing_to_be_the_same_as(sa_client):
    assert sa_client.put("/api/free/normal", json={"slots": "-" * 90}).status_code == 422


@pytest.mark.parametrize("slots", ["1" * 89, "2" * 90, "1" * 91, "1" * 90 + "\n"])
def test_bad_slots(sa_client, slots):
    for week in ("normal", "2026-12-14"):
        assert sa_client.put(f"/api/free/{week}", json={"slots": slots}).status_code == 422


def test_note_length(sa_client):
    assert sa_client.put("/api/free/2026-12-14", json={"slots": ALL_BUSY, "note": "x" * 60}).status_code == 200
    assert sa_client.put("/api/free/2026-12-14", json={"slots": ALL_BUSY, "note": "x" * 61}).status_code == 422


def test_normal_cannot_be_removed(sa_client):
    sa_client.put("/api/free/normal", json={"slots": MON_MORNING})
    assert sa_client.delete("/api/free/normal").status_code == 422
    assert sa_client.get("/api/free").json()["normal"] == MON_MORNING


def test_this_week_allowed_and_past_weeks_hidden(sa_client, db):
    assert sa_client.put("/api/free/2026-12-07", json={"slots": ALL_BUSY}).status_code == 200
    maria_id = sa_client.get("/api/me").json()["id"]
    db.add(FreeHours(user_id=maria_id, week="2026-11-30", slots=ALL_BUSY))
    db.commit()
    assert [w["week"] for w in sa_client.get("/api/free").json()["weeks"]] == ["2026-12-07"]


def test_manager_refused(manager_client):
    assert manager_client.get("/api/free").status_code == 403
    assert manager_client.put("/api/free/normal", json={"slots": ALL_BUSY}).status_code == 403


def test_signed_out_refused(client):
    assert client.get("/api/free").status_code == 401


def test_only_own_rows(sa_client, db):
    other = make_user(db, "zoe@ttu.edu", "sa", name="Zoe")
    db.add_all([FreeHours(user_id=other.id, week="normal", slots=MON_MORNING),
                FreeHours(user_id=other.id, week="2026-12-14", slots=MON_MORNING)])
    db.commit()
    assert sa_client.get("/api/free").json() == {"this_week": "2026-12-07", "normal": ALL_BUSY, "weeks": [],
                                                 "posted": [], "has_posted_shifts": False}
    assert sa_client.delete("/api/free/2026-12-14").status_code == 404  # Zoe's week, not Maria's


@pytest.mark.parametrize("utc,monday", [("2026-12-14T05:30:00+00:00", date(2026, 12, 7)),   # still Sunday night in Texas
                                        ("2026-12-14T06:30:00+00:00", date(2026, 12, 14))])  # Monday, 12:30 AM
def test_week_starts_monday_in_texas(monkeypatch, utc, monday):
    from datetime import datetime

    from app import free
    monkeypatch.setattr(free, "now", lambda: datetime.fromisoformat(utc))
    assert free.this_monday() == monday


# ── posted weeks are frozen ──────────────────────────────────────────────────
LOCKED = "That week is posted. To get out of a shift, use Can't make it in My shifts."


def post(db, week: str, published: bool = True) -> None:
    from app.models import Schedule, now

    db.add(Schedule(week=week, published_at=now() if published else None))
    db.commit()


def test_posted_week_locked(sa_client, db):
    maria = db.scalars(select(User).where(User.email == "maria@ttu.edu")).one()
    db.add(FreeHours(user_id=maria.id, week="2026-12-14", slots="-" * 90))  # saved before Ceasar posted
    post(db, "2026-12-14")
    post(db, "2026-12-21", published=False)
    for r in (sa_client.put("/api/free/2026-12-14", json={"slots": ALL_BUSY}), sa_client.delete("/api/free/2026-12-14")):
        assert r.status_code == 409 and r.json()["detail"] == LOCKED
    assert sa_client.put("/api/free/2026-12-21", json={"slots": ALL_BUSY}).status_code == 200  # a draft week is fine
    assert sa_client.put("/api/free/normal", json={"slots": MON_MORNING}).status_code == 200  # normal week always saves


def test_free_lists_posted(sa_client, db):
    from app.models import Shift

    maria = db.scalars(select(User).where(User.email == "maria@ttu.edu")).one()
    post(db, "2026-11-30")  # past
    post(db, "2026-12-07")
    post(db, "2026-12-14", published=False)
    db.add_all([FreeHours(user_id=maria.id, week="2026-12-07", slots="-" * 90),
                FreeHours(user_id=maria.id, week="2026-12-14", slots="-" * 90)])
    db.commit()
    r = sa_client.get("/api/free").json()
    assert r["posted"] == ["2026-12-07"] and r["has_posted_shifts"] is False
    assert [w["week"] for w in r["weeks"]] == ["2026-12-14"]  # a posted week's different week no longer counts: hidden
    db.add(Shift(week="2026-12-07", slot=4, user_id=maria.id))
    db.commit()
    assert sa_client.get("/api/free").json()["has_posted_shifts"] is True
