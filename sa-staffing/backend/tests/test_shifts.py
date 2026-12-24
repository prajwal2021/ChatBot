"""A student's shifts, open spots and pick-up."""
import threading
import time
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.free import CENTRAL
from app import models
from app.models import FreeHours, Schedule, Shift, now as utc_now
from app.draft import Rules
from app.shifts import best_part, problem, runs, slot_start, stretches
from tests.conftest import make_user, needs_db

ALL = "1" * 90
never = lambda s: False  # noqa: E731 - nothing has started


def test_runs():
    assert runs([0, 1, 2, 5, 17, 18]) == [(0, 2), (5, 5), (17, 17), (18, 18)]


def test_slot_start():
    assert slot_start("2026-12-21", 2) == datetime(2026, 12, 21, 9, 0, tzinfo=CENTRAL)
    assert slot_start("2026-12-21", 18 + 17) == datetime(2026, 12, 22, 16, 30, tzinfo=CENTRAL)


def test_stretches_basic():
    assert stretches({2, 3, 4, 20}, ALL, set(), never) == [(2, 4), (20, 20)]


def test_stretches_not_free_or_mine():
    free = "1" * 3 + "0" + "1" * 86  # not free for slot 3
    assert stretches({1, 2, 3, 4, 5}, free, {5}, never) == [(1, 2), (4, 4)]


def test_stretches_started_skipped():
    assert stretches({0, 1, 2, 3}, ALL, set(), lambda s: s < 2) == [(2, 3)]


RULES = Rules()  # 2 to 6 h a shift, 20 h a week
H36 = set(range(18, 30)) | set(range(36, 48)) | set(range(54, 66))  # 6 h on Tue, Wed and Thu


@pytest.mark.parametrize("a, b, mine, why", [
    (12, 17, set(), None),  # Mon 2:00-5:00
    (0, 3, H36, None),  # exactly 20 h
    (0, 4, H36, "This would put you over 20 h this week"),
    (0, 11, set(), None),  # exactly 6 h
    (0, 12, set(), "Too long: shifts can be at most 6 h in a row"),
    (6, 12, set(range(6)), "Too long: shifts can be at most 6 h in a row"),  # with the 3 h right before it
    (4, 9, set(range(4)) | set(range(10, 14)), "Too long: shifts can be at most 6 h in a row"),  # joins both sides
    (3, 5, set(), "Too short: shifts must be at least 2 h"),
    (8, 8, set(range(4, 8)), None),  # 30 minutes more on their own 2 h
    (18, 18, set(range(14, 18)), "Too short: shifts must be at least 2 h"),  # Tue 8:00 doesn't join Monday's shift
])
def test_problem(a, b, mine, why):
    assert problem(a, b, mine, RULES) == why


def test_best_part_is_the_longest_allowed():
    assert best_part([(0, 17)], set(), RULES, (0, 17)) == (0, 11)
    assert best_part([(0, 17)], H36, RULES, (0, 17)) == (0, 3)  # 2 h left this week
    assert best_part([(4, 9)], set(range(4)) | set(range(10, 14)), RULES, (4, 9)) == (4, 8)  # stops before the next shift


def test_best_part_none():
    assert best_part([(20, 20)], set(), RULES, (20, 20)) is None  # a lone half hour
    assert best_part([(0, 17)], H36 | {72, 73}, RULES, (0, 17)) is None  # 1 h left, the shortest shift is 2 h


def test_best_part_covers_the_hours_wanted():
    assert best_part([(0, 17)], set(), RULES, (14, 17)) == (14, 17)  # not the earliest 6 h, which would miss them
    assert best_part([(0, 17)], set(), RULES, (10, 11)) == (8, 11)  # 1 h wanted: the shortest shift around it
    assert best_part([(0, 5), (8, 17)], set(), RULES, (4, 13)) == (8, 13)  # the stretch covering most of it
    assert best_part([(0, 5)], set(), RULES, (8, 11)) is None


# ── with the database ─────────────────────────────────────────────────────────
THIS, NEXT = "2026-12-14", "2026-12-21"
GAP = range(2, 8)  # Mon 9:00-12:00 this week: 6 people instead of 7


@pytest.fixture()
def week(db, monkeypatch):
    """Monday Dec 14, 7:00 AM. This week published with 7 people on every slot but one short at GAP; next week a draft."""
    monkeypatch.setattr("app.free.this_monday", lambda: date(2026, 12, 14))
    monkeypatch.setattr("app.shifts.now", lambda: datetime(2026, 12, 14, 7, 0, tzinfo=CENTRAL))
    db.add_all([Schedule(week=THIS, published_at=utc_now()), Schedule(week=NEXT)])
    fillers = [make_user(db, f"f{i}@ttu.edu", "sa", name=f"F{i}").id for i in range(7)]  # never free, so never offered spots
    db.add_all(Shift(week=THIS, slot=s, user_id=u) for s in range(90) for u in fillers if not (u == fillers[0] and s in GAP))
    db.commit()
    return fillers


def sa(db, name: str, free: str = ALL) -> tuple[int, TestClient]:
    """A signed-up student with that normal week, and a browser signed in as them."""
    from app import main

    u = make_user(db, f"{name}@ttu.edu", "sa", password="longenough1", name=name)
    db.add(FreeHours(user_id=u.id, week="normal", slots=free))
    db.commit()
    c = TestClient(main.app)
    assert c.post("/api/login", json={"email": f"{name}@ttu.edu", "password": "longenough1"}).status_code == 200
    return u.id, c


def put_on(db, week: str, uid: int, slots) -> None:
    db.add_all(Shift(week=week, slot=s, user_id=uid) for s in slots)
    db.commit()


def spans(w: dict) -> list[tuple[int, int]]:
    """The open stretches of one week in the answer."""
    return [(o["first"], o["last"]) for o in w["open"]]


@needs_db
def test_my_shifts(db, week):
    ana, c = sa(db, "ana")
    put_on(db, THIS, ana, range(20, 26))
    r = c.get("/api/shifts").json()
    assert r["notice_hours"] == 0
    assert [w["week"] for w in r["weeks"]] == [THIS, NEXT]
    assert r["weeks"][0]["published"] and r["weeks"][0]["shifts"] == [{"first": 20, "last": 25, "can_drop": True}]


@needs_db
def test_unpublished_hidden(db, week):
    ana, c = sa(db, "ana")
    put_on(db, NEXT, ana, range(0, 6))
    assert c.get("/api/shifts").json()["weeks"][1] == {"week": NEXT, "published": False, "shifts": [], "open": []}


@needs_db
def test_open_shows_everyone_not_on_it(db, week):
    _, bo = sa(db, "bo")
    _, cy = sa(db, "cy", free="0" * 90)
    dee, dee_c = sa(db, "dee")
    db.execute(Shift.__table__.delete().where(Shift.week == THIS, Shift.slot == 2, Shift.user_id == week[1]))
    put_on(db, THIS, dee, [2])  # slot 2 stays short, but Dee is already on it
    assert spans(bo.get("/api/shifts").json()["weeks"][0]) == [(2, 7)]
    assert spans(cy.get("/api/shifts").json()["weeks"][0]) == [(2, 7)]  # not free then, can still pick up
    assert spans(dee_c.get("/api/shifts").json()["weeks"][0]) == [(3, 7)]


@needs_db
def test_pickup(db, week):
    ana, c = sa(db, "ana")
    r = c.post(f"/api/shifts/{THIS}/pickup", json={"first": 2, "last": 7})
    assert r.status_code == 200
    w = r.json()["weeks"][0]
    assert w["shifts"] == [{"first": 2, "last": 7, "can_drop": True}] and w["open"] == []
    assert sorted(db.scalars(select(Shift.slot).where(Shift.user_id == ana))) == list(GAP)
    assert c.get("/api/shifts").json()["weeks"][0]["open"] == []


@needs_db
def test_pickup_partial_ok(db, week):
    _, c = sa(db, "ana")
    r = c.post(f"/api/shifts/{THIS}/pickup", json={"first": 2, "last": 5})  # 2 h of the 3 h gap
    assert r.status_code == 200
    assert spans(r.json()["weeks"][0]) == [(6, 7)]  # joins her new shift, so long enough


@needs_db
def test_pickup_covered_409(db, week):
    _, c = sa(db, "ana")
    for first, last in [(8, 9), (6, 9)]:  # full, and partly full
        r = c.post(f"/api/shifts/{THIS}/pickup", json={"first": first, "last": last})
        assert r.status_code == 409 and r.json()["detail"] == "Already covered"


@needs_db
def test_pickup_race_one_wins(db, week, monkeypatch):
    from app import shifts

    put_on(db, THIS, week[0], GAP[4:])  # only slots 2-5 (Mon 9:00-11:00) are short now
    check = shifts.my_open

    def slow_check(*a, **k):  # holds the check open, so without the lock both taps would see the spot as free
        out = check(*a, **k)
        time.sleep(0.3)
        return out

    monkeypatch.setattr(shifts, "my_open", slow_check)
    clients = [sa(db, "ana")[1], sa(db, "bo")[1]]
    start, codes = threading.Barrier(2), []

    def tap(c: TestClient) -> None:
        start.wait()
        codes.append(c.post(f"/api/shifts/{THIS}/pickup", json={"first": 2, "last": 5}).status_code)

    threads = [threading.Thread(target=tap, args=(c,)) for c in clients]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [200, 409]
    assert len(db.scalars(select(Shift).where(Shift.week == THIS, Shift.slot == 2)).all()) == 7


@needs_db
def test_pickup_unpublished_404(db, week):
    _, c = sa(db, "ana")
    for w in (NEXT, "2026-12-28"):  # a draft, and a week never opened
        r = c.post(f"/api/shifts/{w}/pickup", json={"first": 2, "last": 2})
        assert r.status_code == 404 and r.json()["detail"] == "Not posted yet"


@needs_db
def test_manager_forbidden(manager_client, week):
    assert manager_client.get("/api/shifts").status_code == 403
    assert manager_client.post(f"/api/shifts/{THIS}/pickup", json={"first": 2, "last": 2}).status_code == 403


@needs_db
def test_pickup_bad_range_422(db, week):
    _, c = sa(db, "ana")
    for first, last in [(7, 2), (-1, 2), (88, 90), (17, 18)]:  # reversed, out of range, crosses into Tuesday
        r = c.post(f"/api/shifts/{THIS}/pickup", json={"first": first, "last": last})
        assert r.status_code == 422 and r.json()["detail"] == "Pick a shift on one day"


@needs_db
def test_pickups_off(db, week):
    from app.models import Settings

    db.add(Settings(id=1, auto_fill=False, notice_hours=0, allow_pickups=False))
    db.commit()
    _, c = sa(db, "maria")
    assert c.get("/api/shifts").json()["weeks"][0]["open"] == []
    r = c.post(f"/api/shifts/{THIS}/pickup", json={"first": 2, "last": 7})
    assert r.status_code == 409 and r.json()["detail"] == "Pick-ups are turned off"


@needs_db
def test_too_short_pickup(db, week):
    put_on(db, THIS, week[0], GAP[1:])  # only slot 2 (Mon 9:00-9:30) is short: a lone 30-minute spot
    _, c = sa(db, "maria")
    assert c.get("/api/shifts").json()["weeks"][0]["open"] == []
    r = c.post(f"/api/shifts/{THIS}/pickup", json={"first": 2, "last": 2})
    assert r.status_code == 409 and r.json()["detail"] == "Too short: shifts must be at least 2 h"


@needs_db
def test_partial_pickup_too_short(db, week):
    _, c = sa(db, "maria")  # open 2-7; taking 3-4 alone would be a 1-hour shift, under the 2-hour minimum
    r = c.post(f"/api/shifts/{THIS}/pickup", json={"first": 3, "last": 4})
    assert r.status_code == 409 and r.json()["detail"] == "Too short: shifts must be at least 2 h"


@pytest.fixture()
def empty_week(db, week):
    """This week with nobody on it: every slot is open."""
    db.execute(Shift.__table__.delete())
    db.commit()


@needs_db
def test_open_shows_every_day_in_full(db, empty_week):
    _, c = sa(db, "ana")
    assert c.get("/api/shifts").json()["weeks"][0]["open"] == [
        {"first": d * 18, "last": d * 18 + 17, "best": [d * 18, d * 18 + 11]} for d in range(5)]


@needs_db
@pytest.mark.parametrize("first, last", [(12, 17), (72, 75)])  # Mon 2:00-5:00, Fri 8:00-10:00
def test_pickup_any_part(db, empty_week, first, last):
    _, c = sa(db, "ana")
    r = c.post(f"/api/shifts/{THIS}/pickup", json={"first": first, "last": last})
    assert r.status_code == 200
    assert r.json()["weeks"][0]["shifts"] == [{"first": first, "last": last, "can_drop": True}]


@needs_db
def test_pickup_over_cap(db, empty_week):
    ana, c = sa(db, "ana")
    put_on(db, THIS, ana, H36)
    r = c.post(f"/api/shifts/{THIS}/pickup", json={"first": 0, "last": 4})
    assert r.status_code == 409 and r.json()["detail"] == "This would put you over 20 h this week"
    assert c.post(f"/api/shifts/{THIS}/pickup", json={"first": 0, "last": 3}).status_code == 200
    assert c.get("/api/shifts").json()["weeks"][0]["open"] == []  # at the cap: nothing left to offer


@needs_db
def test_pickup_started(db, empty_week, monkeypatch):
    monkeypatch.setattr("app.shifts.now", lambda: datetime(2026, 12, 14, 9, 10, tzinfo=CENTRAL))
    _, c = sa(db, "ana")
    r = c.post(f"/api/shifts/{THIS}/pickup", json={"first": 2, "last": 7})
    assert r.status_code == 409 and r.json()["detail"] == "That time has already started"


@needs_db
def test_helpers_get_the_hours_needed(db, empty_week):
    """The whole day is short, but Ceasar asks about Mon 3:00-5:00: the text must be about those hours."""
    from app.shifts import helpers

    bo, _ = sa(db, "bo")
    db.get(models.User, bo).phone = "8065550111"
    db.commit()
    assert [part for _, part in helpers(db, THIS, 14, 17, exclude=0)] == [(14, 17)]


# ── can't make it ─────────────────────────────────────────────────────────────
@pytest.fixture()
def sent(monkeypatch) -> list[tuple[str, str]]:
    """Every text the app sends, as (phone, body)."""
    out: list[tuple[str, str]] = []
    monkeypatch.setattr("app.texts.send_text", lambda phone, body: out.append((phone, body)))
    return out


@pytest.fixture()
def ceasar(db):
    return make_user(db, "ceasar@ttu.edu", "manager", password="longenough1", name="Ceasar Diaz", phone="8065550100")


def gaps(db, auto_fill=False, notice_hours=0) -> None:
    from app.models import Settings

    db.add(Settings(id=1, auto_fill=auto_fill, notice_hours=notice_hours, allow_pickups=True))
    db.commit()


@needs_db
def test_drop(db, week, sent, ceasar):
    from app.models import Alert

    ana, c = sa(db, "ana")
    db.get(models.User, ana).name = "Ana Ruiz"
    put_on(db, THIS, ana, GAP)  # Mon 9:00-12:00, now full
    r = c.post(f"/api/shifts/{THIS}/drop", json={"first": 2, "last": 7})
    assert r.status_code == 200
    assert r.json()["weeks"][0]["shifts"] == [] and r.json()["weeks"][0]["open"] == []  # never offered her own gap
    assert not db.scalars(select(Shift).where(Shift.user_id == ana)).all()
    a = db.scalars(select(Alert)).one()
    assert (a.week, a.user_id, a.first_slot, a.last_slot, a.dismissed_at) == (THIS, ana, 2, 7, None)
    assert sent == [("8065550100", "Ana Ruiz can't make Mon Dec 14, 9:00–12:00. Open the schedule: http://localhost:3020/schedule?week=2026-12-14")]
    _, bo = sa(db, "bo")
    assert spans(bo.get("/api/shifts").json()["weeks"][0]) == [(2, 7)]


@needs_db
def test_drop_must_be_whole_shift(db, week, sent):
    ana, c = sa(db, "ana")
    put_on(db, THIS, ana, GAP)
    for first, last in [(2, 6), (20, 25)]:  # one slot short of her shift; not hers at all
        r = c.post(f"/api/shifts/{THIS}/drop", json={"first": first, "last": last})
        assert r.status_code == 404 and r.json()["detail"] == "Not your shift"


@needs_db
def test_drop_refused_after_start(db, week, sent, monkeypatch):
    ana, c = sa(db, "ana")
    put_on(db, THIS, ana, GAP)
    monkeypatch.setattr("app.shifts.now", lambda: datetime(2026, 12, 14, 9, 30, tzinfo=CENTRAL))
    r = c.post(f"/api/shifts/{THIS}/drop", json={"first": 2, "last": 7})
    assert r.status_code == 409 and r.json()["detail"] == "Too late to drop this shift"
    assert c.get("/api/shifts").json()["weeks"][0]["shifts"][0]["can_drop"] is False


@needs_db
def test_drop_respects_notice(db, week, sent):
    gaps(db, notice_hours=24)
    ana, c = sa(db, "ana")
    put_on(db, THIS, ana, list(GAP) + list(range(20, 26)))  # Mon 9:00 (in 2 h) and Tue 9:00 (in 26 h)
    assert [s["can_drop"] for s in c.get("/api/shifts").json()["weeks"][0]["shifts"]] == [False, True]
    assert c.post(f"/api/shifts/{THIS}/drop", json={"first": 2, "last": 7}).status_code == 409
    assert c.post(f"/api/shifts/{THIS}/drop", json={"first": 20, "last": 25}).status_code == 200


@needs_db
def test_drop_unpublished_404(db, week, sent):
    ana, c = sa(db, "ana")
    put_on(db, NEXT, ana, GAP)
    r = c.post(f"/api/shifts/{NEXT}/drop", json={"first": 2, "last": 7})
    assert r.status_code == 404 and r.json()["detail"] == "Not posted yet"


@needs_db
def test_drop_manual_no_helper_texts(db, week, sent, ceasar):
    ana, c = sa(db, "ana")
    put_on(db, THIS, ana, GAP)
    bo, _ = sa(db, "bo")
    db.get(models.User, bo).phone = "8065550111"
    db.commit()
    c.post(f"/api/shifts/{THIS}/drop", json={"first": 2, "last": 7})
    assert [p for p, _ in sent] == ["8065550100"]  # only Ceasar


@needs_db
def test_drop_auto_texts_helpers(db, week, sent, ceasar):
    gaps(db, auto_fill=True)
    ana, c = sa(db, "ana")
    db.get(models.User, ana).phone = "8065550110"
    put_on(db, THIS, ana, GAP)
    bo, _ = sa(db, "bo")
    cy, _ = sa(db, "cy", "1" * 6 + "0" * 84)  # free Mon 8:00-11:00 only: her part of the gap is 9:00-11:00
    ed, _ = sa(db, "ed", "0" * 90)  # signed up but not free then: can pick it up, gets no text
    db.get(models.User, ed).phone = "8065550114"
    dee = make_user(db, "dee@ttu.edu", "sa", name="dee", phone="8065550113")  # invited, not signed up
    db.add(models.FreeHours(user_id=dee.id, week="normal", slots=ALL))
    db.get(models.User, bo).phone = "8065550111"
    db.get(models.User, cy).phone = "8065550112"
    db.commit()
    from app.schedule import live_free  # the week was published by hand above: take the snapshot publishing would

    db.add_all(models.PostedFree(week=THIS, user_id=u, slots=f) for u, f in live_free(db, THIS).items())
    db.commit()
    c.post(f"/api/shifts/{THIS}/drop", json={"first": 2, "last": 7})
    to = dict(sent)
    assert set(to) == {"8065550100", "8065550111", "8065550112"}  # Ceasar, Bo, Cy; not Ana (dropped it), Ed (not free), Dee (invited)
    assert to["8065550111"] == "Ceasar needs help Mon Dec 14, 9:00–12:00. First to pick it up gets it: http://localhost:3020/my-shifts"
    assert to["8065550112"] == "Ceasar needs help Mon Dec 14, 9:00–11:00. First to pick it up gets it: http://localhost:3020/my-shifts"
