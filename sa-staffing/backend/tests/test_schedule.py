"""Ceasar's Schedule: drafting a week, editing it, publishing it, and the draft rules."""
from datetime import date, datetime

import pytest
from sqlalchemy import select

from app.models import DraftRules, FreeHours, Schedule, Shift, User
from app.free import CENTRAL
from tests.conftest import make_user, needs_db

pytestmark = needs_db

ALL, NONE = "1" * 90, "0" * 90
THIS, NEXT, PAST = "2026-12-14", "2026-12-21", "2026-12-07"
DEFAULTS = {"need": 7, "min_slots": 4, "max_slots": 12, "gap_slots": 2, "cap_slots": 40}


@pytest.fixture()
def sched_client(manager_client, monkeypatch):
    """Ceasar, signed in, in the week of Monday Dec 14, 2026."""
    monkeypatch.setattr("app.free.this_monday", lambda: date(2026, 12, 14))
    return manager_client


def add_sas(db, n: int, slots: str = ALL) -> list[int]:
    """n students (invited is enough) whose normal week is `slots`."""
    ids = []
    for i in range(n):
        u = make_user(db, f"s{i}@ttu.edu", "sa", name=f"S{i:02d}")
        db.add(FreeHours(user_id=u.id, week="normal", slots=slots))
        ids.append(u.id)
    db.commit()
    return ids


def test_sa_refused(client, db):
    make_user(db, "maria@ttu.edu", "sa", password="longenough1", name="Maria")
    client.post("/api/login", json={"email": "maria@ttu.edu", "password": "longenough1"})
    assert client.get(f"/api/schedule/{NEXT}").status_code == 403
    assert client.get("/api/schedule/rules").status_code == 403


def test_get_drafts_next_week(sched_client, db):
    add_sas(db, 21)
    v = sched_client.get(f"/api/schedule/{NEXT}").json()
    assert v["week"] == NEXT and v["editable"] and v["exists"] and v["published_at"] is None
    assert all(len(people) == 7 for people in v["slots"]) and len(v["slots"]) == 90
    assert v["rules"] == DEFAULTS
    assert len(v["students"]) == 21 and sum(s["hours"] for s in v["students"]) == 7 * 45
    assert len(db.scalars(select(Schedule)).all()) == 1


def test_get_twice_keeps_edits(sched_client, db):
    add_sas(db, 21)
    first = sched_client.get(f"/api/schedule/{NEXT}").json()["slots"][0][0]
    assert sched_client.delete(f"/api/schedule/{NEXT}/shifts/{first}?slot=0").status_code == 200
    assert len(sched_client.get(f"/api/schedule/{NEXT}").json()["slots"][0]) == 6


def test_past_week_read_only(sched_client, db):
    [u] = add_sas(db, 1)
    v = sched_client.get(f"/api/schedule/{PAST}").json()
    assert not v["editable"] and not v["exists"] and v["slots"] == [[]] * 90
    assert db.scalars(select(Schedule)).all() == []
    r = sched_client.put(f"/api/schedule/{PAST}/shifts/{u}?slot=0")
    assert r.status_code == 422 and r.json()["detail"] == "Past weeks can't be changed"


@pytest.mark.parametrize("week,msg", [("2026-12-15", "Pick a Monday"), ("nope", "Pick a Monday"),
                                      ("2026-12-28", "Pick this week or next")])
def test_bad_week(sched_client, week, msg):
    r = sched_client.get(f"/api/schedule/{week}")
    assert r.status_code == 422 and r.json()["detail"] == msg


def test_add_anyone(sched_client, db):
    u = make_user(db, "new@ttu.edu", "sa", name="Newbie")  # invited, no free hours: Ceasar can still add them
    sched_client.get(f"/api/schedule/{NEXT}")
    v = sched_client.put(f"/api/schedule/{NEXT}/shifts/{u.id}?slot=5").json()
    assert v["slots"][5] == [u.id]
    assert [s["hours"] for s in v["students"] if s["id"] == u.id] == [0.5]


def test_add_twice_remove_absent(sched_client, db):
    [u] = add_sas(db, 1, NONE)
    sched_client.get(f"/api/schedule/{NEXT}")
    sched_client.put(f"/api/schedule/{NEXT}/shifts/{u}?slot=3")
    assert sched_client.put(f"/api/schedule/{NEXT}/shifts/{u}?slot=3").status_code == 200
    assert len(db.scalars(select(Shift)).all()) == 1
    assert sched_client.delete(f"/api/schedule/{NEXT}/shifts/{u}?slot=4").status_code == 200


def block(slots) -> str:
    return "&".join(f"slot={s}" for s in slots)


def test_add_and_remove_a_block(sched_client, db):
    a, b = add_sas(db, 2, NONE)
    sched_client.get(f"/api/schedule/{NEXT}")
    sched_client.put(f"/api/schedule/{NEXT}/shifts/{a}?slot=3")  # already on part of the block: kept, not an error
    sched_client.put(f"/api/schedule/{NEXT}/shifts/{b}?slot=3")
    v = sched_client.put(f"/api/schedule/{NEXT}/shifts/{a}?{block(range(2, 8))}").json()
    assert [i for i, people in enumerate(v["slots"]) if a in people] == [2, 3, 4, 5, 6, 7]
    assert [s["hours"] for s in v["students"] if s["id"] == a] == [3]
    v = sched_client.delete(f"/api/schedule/{NEXT}/shifts/{a}?{block(range(3, 6))}").json()
    assert [i for i, people in enumerate(v["slots"]) if a in people] == [2, 6, 7]
    assert v["slots"][3] == [b]  # nobody else is touched


def test_block_is_all_or_nothing(sched_client, db):
    [u] = add_sas(db, 1, NONE)
    sched_client.get(f"/api/schedule/{NEXT}")
    for bad in ("slot=88&slot=89&slot=90", "slot=-1&slot=0"):
        assert sched_client.put(f"/api/schedule/{NEXT}/shifts/{u}?{bad}").status_code == 422
    assert sched_client.put(f"/api/schedule/{NEXT}/shifts/{u}").status_code == 422  # no slots at all
    assert sched_client.put(f"/api/schedule/{NEXT}/shifts/{u}?slot=5&slot=5").status_code == 200  # a repeat counts once
    assert [(s.slot, s.user_id) for s in db.scalars(select(Shift))] == [(5, u)]


def test_bad_slot_and_user(sched_client, db):
    [u] = add_sas(db, 1)
    sched_client.get(f"/api/schedule/{NEXT}")
    r = sched_client.put(f"/api/schedule/{NEXT}/shifts/{u}?slot=90")
    assert r.status_code == 422 and r.json()["detail"] == "Slot must be 0 to 89"
    manager = db.scalar(select(User).where(User.role == "manager"))
    r = sched_client.put(f"/api/schedule/{NEXT}/shifts/{manager.id}?slot=0")
    assert r.status_code == 404 and r.json()["detail"] == "No such student"


def test_write_before_open(sched_client, db):
    [u] = add_sas(db, 1)
    r = sched_client.put(f"/api/schedule/{NEXT}/shifts/{u}?slot=0")
    assert r.status_code == 404 and r.json()["detail"] == "Open the week first"


def test_redraft_only_that_week(sched_client, db):
    [u] = add_sas(db, 1, NONE)
    for week in (THIS, NEXT):
        sched_client.get(f"/api/schedule/{week}")
        sched_client.put(f"/api/schedule/{week}/shifts/{u}?slot=0")
    v = sched_client.post(f"/api/schedule/{NEXT}/redraft").json()
    assert v["slots"][0] == []  # not free, so the fresh draft doesn't have them
    assert sched_client.get(f"/api/schedule/{THIS}").json()["slots"][0] == [u]


def test_published_week_is_locked(sched_client, db):
    [u] = add_sas(db, 1)
    sched_client.get(f"/api/schedule/{NEXT}")
    assert sched_client.post(f"/api/schedule/{NEXT}/publish").json()["published_at"]
    r = sched_client.post(f"/api/schedule/{NEXT}/redraft")
    assert r.status_code == 409 and r.json()["detail"] == "Unpublish first"
    for method in ("PUT", "DELETE"):
        r = sched_client.request(method, f"/api/schedule/{NEXT}/shifts/{u}?slot=0")
        assert r.status_code == 409 and r.json()["detail"] == "Unpublish first"


def test_unpublish_reopens_week(sched_client, db):
    [u] = add_sas(db, 1, NONE)
    sched_client.get(f"/api/schedule/{NEXT}")
    sched_client.post(f"/api/schedule/{NEXT}/publish")
    assert sched_client.post(f"/api/schedule/{NEXT}/unpublish").json()["published_at"] is None
    assert sched_client.put(f"/api/schedule/{NEXT}/shifts/{u}?slot=0").json()["slots"][0] == [u]
    assert sched_client.post(f"/api/schedule/{NEXT}/redraft").status_code == 200


def test_republish_updates_time(sched_client, db, monkeypatch):
    from datetime import datetime, timezone

    sched_client.get(f"/api/schedule/{NEXT}")
    monkeypatch.setattr("app.schedule.now", lambda: datetime(2026, 12, 15, 14, 0, tzinfo=timezone.utc))
    assert sched_client.post(f"/api/schedule/{NEXT}/publish").json()["published_at"] == "2026-12-15T14:00:00+00:00"
    sched_client.post(f"/api/schedule/{NEXT}/unpublish")
    monkeypatch.setattr("app.schedule.now", lambda: datetime(2026, 12, 16, 9, 30, tzinfo=timezone.utc))
    assert sched_client.post(f"/api/schedule/{NEXT}/publish").json()["published_at"] == "2026-12-16T09:30:00+00:00"


def test_unpublish_past_week_refused(sched_client):
    r = sched_client.post(f"/api/schedule/{PAST}/unpublish")
    assert r.status_code == 422 and r.json()["detail"] == "Past weeks can't be changed"


def test_uses_different_week(sched_client, db):
    [u] = add_sas(db, 1)
    db.add(FreeHours(user_id=u, week=NEXT, slots=NONE))  # out of town that week
    db.commit()
    v = sched_client.get(f"/api/schedule/{NEXT}").json()
    assert all(p == [] for p in v["slots"]) and v["students"][0]["free"] == NONE
    assert any(sched_client.get(f"/api/schedule/{THIS}").json()["slots"])


def test_rules_default_then_save(sched_client, db):
    assert sched_client.get("/api/schedule/rules").json() == DEFAULTS
    assert sched_client.put("/api/schedule/rules", json=DEFAULTS | {"need": 5}).json()["need"] == 5
    sched_client.put("/api/schedule/rules", json=DEFAULTS | {"need": 6})
    assert sched_client.get("/api/schedule/rules").json()["need"] == 6
    assert len(db.scalars(select(DraftRules)).all()) == 1


@pytest.mark.parametrize("bad", [{"need": 0}, {"need": 31}, {"min_slots": 0}, {"max_slots": 3, "min_slots": 4},
                                 {"max_slots": 19}, {"gap_slots": 0}, {"gap_slots": 17}, {"cap_slots": 0},
                                 {"cap_slots": 59},
                                 {"cap_slots": 3}])  # cap under the 2 h minimum: nobody could ever start
def test_rules_bad_values(sched_client, db, bad):
    r = sched_client.put("/api/schedule/rules", json=DEFAULTS | bad)
    assert r.status_code == 422 and r.json()["detail"] == "Check the draft rules"
    assert db.scalars(select(DraftRules)).all() == []


def test_rule_change_keeps_schedule_until_redraft(sched_client, db):
    add_sas(db, 7)
    assert len(sched_client.get(f"/api/schedule/{NEXT}").json()["slots"][0]) == 7
    sched_client.put("/api/schedule/rules", json=DEFAULTS | {"need": 3})
    assert len(sched_client.get(f"/api/schedule/{NEXT}").json()["slots"][0]) == 7
    v = sched_client.post(f"/api/schedule/{NEXT}/redraft").json()
    assert len(v["slots"][0]) == 3 and v["rules"]["need"] == 3


# ── piece 4: snapshot, texts, alerts, helpers ───────────────────────────────
@pytest.fixture()
def sent(monkeypatch) -> list[tuple[str, str]]:
    """Every text the app sends, as (phone, body)."""
    out: list[tuple[str, str]] = []
    monkeypatch.setattr("app.texts.send_text", lambda phone, body: out.append((phone, body)))
    return out


def signed_up(db, name: str, phone: str | None, slots: str = ALL) -> int:
    u = make_user(db, f"{name}@ttu.edu", "sa", password="longenough1", name=name, phone=phone)
    db.add(FreeHours(user_id=u.id, week="normal", slots=slots))
    db.commit()
    return u.id


def test_publish_snapshots_free(sched_client, db, sent):
    from app.schedule import free_for_week

    [u] = add_sas(db, 1)
    sched_client.get(f"/api/schedule/{NEXT}")
    sched_client.get(f"/api/schedule/{THIS}")  # stays a draft
    sched_client.post(f"/api/schedule/{NEXT}/publish")
    db.scalars(select(FreeHours).where(FreeHours.user_id == u)).one().slots = NONE  # changes their normal week after
    db.commit()
    late = signed_up(db, "late", "8065550199")  # signed up after the publish
    assert free_for_week(db, NEXT)[u] == ALL and free_for_week(db, NEXT)[late] == NONE  # frozen
    assert free_for_week(db, THIS)[u] == NONE and free_for_week(db, THIS)[late] == ALL  # a draft follows the change
    sched_client.post(f"/api/schedule/{NEXT}/unpublish")
    assert free_for_week(db, NEXT)[u] == NONE  # unpublished: open again
    sched_client.post(f"/api/schedule/{NEXT}/publish")
    assert free_for_week(db, NEXT)[u] == NONE  # new snapshot


def test_publish_texts(sched_client, db, sent):
    signed_up(db, "ana", "8065550101")
    signed_up(db, "bo", None)  # no phone
    make_user(db, "cy@ttu.edu", "sa", name="cy", phone="8065550103")  # invited, not signed up
    v = sched_client.get(f"/api/schedule/{NEXT}").json()
    assert v["texts_on_publish"] == 1 and v["republish"] is False
    sched_client.post(f"/api/schedule/{NEXT}/publish")
    assert sent == [("8065550101", POSTED)]
    sched_client.post(f"/api/schedule/{NEXT}/unpublish")
    assert len(sent) == 1  # no unpublish text


POSTED = "Your SA schedule for the week of Dec 21 is posted. Check it here: http://localhost:3020/my-shifts"
CHANGED = "Your SA schedule for the week of Dec 21 changed. Check it here: http://localhost:3020/my-shifts"


def slots_of(db, uid: int) -> list[int]:
    return list(db.scalars(select(Shift.slot).where(Shift.week == NEXT, Shift.user_id == uid)))


def publish_then_unpublish(sched_client, sent) -> None:
    """Open, publish and unpublish next week; forget the texts so far."""
    sched_client.get(f"/api/schedule/{NEXT}")
    sched_client.post(f"/api/schedule/{NEXT}/publish")
    sched_client.post(f"/api/schedule/{NEXT}/unpublish")
    sent.clear()


def test_republish_texts_only_changed(sched_client, db, sent):
    ana, _ = signed_up(db, "ana", "8065550101"), signed_up(db, "bo", "8065550102")
    publish_then_unpublish(sched_client, sent)
    sched_client.delete(f"/api/schedule/{NEXT}/shifts/{ana}?slot={slots_of(db, ana)[0]}")
    v = sched_client.get(f"/api/schedule/{NEXT}").json()
    assert v["texts_on_publish"] == 1 and v["republish"] is True
    sched_client.post(f"/api/schedule/{NEXT}/publish")
    assert sent == [("8065550101", CHANGED)]


def test_republish_without_changes_texts_nobody(sched_client, db, sent):
    signed_up(db, "ana", "8065550101")
    publish_then_unpublish(sched_client, sent)
    assert sched_client.get(f"/api/schedule/{NEXT}").json()["texts_on_publish"] == 0
    sched_client.post(f"/api/schedule/{NEXT}/publish")
    assert sent == []


def test_republish_texts_student_taken_off(sched_client, db, sent):
    ana = signed_up(db, "ana", "8065550101")
    publish_then_unpublish(sched_client, sent)
    for s in slots_of(db, ana):
        sched_client.delete(f"/api/schedule/{NEXT}/shifts/{ana}?slot={s}")
    sched_client.post(f"/api/schedule/{NEXT}/publish")
    assert sent == [("8065550101", CHANGED)]


def test_unpublish_twice_keeps_what_students_saw(sched_client, db, sent):
    ana = signed_up(db, "ana", "8065550101")
    publish_then_unpublish(sched_client, sent)
    sched_client.delete(f"/api/schedule/{NEXT}/shifts/{ana}?slot={slots_of(db, ana)[0]}")
    r = sched_client.post(f"/api/schedule/{NEXT}/unpublish")  # a stale tab: must not save the edit as "what they saw"
    assert r.status_code == 409 and r.json()["detail"] == "Not published"
    sched_client.post(f"/api/schedule/{NEXT}/publish")
    assert sent == [("8065550101", CHANGED)]


def test_republish_ignores_pickups_while_published(sched_client, db, sent):
    ana = signed_up(db, "ana", "8065550101")
    sched_client.get(f"/api/schedule/{NEXT}")
    sched_client.post(f"/api/schedule/{NEXT}/publish")
    spare = next(s for s in range(90) if s not in slots_of(db, ana))
    db.add(Shift(week=NEXT, slot=spare, user_id=ana))  # her own pick-up while published
    db.commit()
    sched_client.post(f"/api/schedule/{NEXT}/unpublish")
    sent.clear()
    sched_client.post(f"/api/schedule/{NEXT}/publish")
    assert sent == []


def test_alerts_in_view_and_dismiss(sched_client, db):
    from datetime import datetime, timezone

    from app.models import Alert

    ana = signed_up(db, "ana", None)
    at = lambda h: datetime(2026, 12, 15, h, tzinfo=timezone.utc)  # noqa: E731
    db.add_all([Alert(week=NEXT, user_id=ana, first_slot=2, last_slot=7, created_at=at(1)),
                Alert(week=NEXT, user_id=ana, first_slot=20, last_slot=25, created_at=at(2)),
                Alert(week=NEXT, user_id=ana, first_slot=40, last_slot=41, created_at=at(3), dismissed_at=at(4)),
                Alert(week=THIS, user_id=ana, first_slot=2, last_slot=7, created_at=at(5))])
    db.commit()
    alerts = sched_client.get(f"/api/schedule/{NEXT}").json()["alerts"]
    assert [(a["name"], a["first"], a["last"]) for a in alerts] == [("ana", 20, 25), ("ana", 2, 7)]  # newest first
    assert sched_client.delete(f"/api/schedule/alerts/{alerts[0]['id']}").json() == {"ok": True}
    assert [a["first"] for a in sched_client.get(f"/api/schedule/{NEXT}").json()["alerts"]] == [2]
    assert sched_client.delete("/api/schedule/alerts/999999").status_code == 404


def test_stretch_at():
    from app.schedule import stretch_at

    slots = [[1, 2]] * 90
    slots[2:8] = [[1]] * 6  # Mon 9:00-12:00 short of need 2
    slots[17] = slots[18] = [1]  # Mon 4:30 and Tue 8:00: different days
    assert stretch_at(slots, 2, 4) == (2, 7)
    assert stretch_at(slots, 2, 17) == (17, 17) and stretch_at(slots, 2, 18) == (18, 18)
    assert stretch_at(slots, 2, 10) is None


@pytest.fixture()
def gap(sched_client, db, monkeypatch):
    """Next week drafted with 21 invited students, 7 on every slot, then one taken off Mon 9:00-12:00 (slots 2-7).
    Bo is signed up and free (snapshot); Cy only free Mon 8:00-11:00; Dee signed up but not free."""
    monkeypatch.setattr("app.shifts.now", lambda: datetime(2026, 12, 14, 7, 0, tzinfo=CENTRAL))
    add_sas(db, 21)
    slots = sched_client.get(f"/api/schedule/{NEXT}").json()["slots"]
    for s in range(2, 8):
        sched_client.delete(f"/api/schedule/{NEXT}/shifts/{slots[s][0]}?slot={s}")
    people = {"bo": signed_up(db, "bo", "8065550111"), "cy": signed_up(db, "cy", "8065550112", "1" * 6 + "0" * 84),
              "dee": signed_up(db, "dee", "8065550113", NONE)}
    return people


def test_helpers_list(sched_client, db, gap, sent):
    r = sched_client.get(f"/api/schedule/{NEXT}/helpers/4")
    assert r.status_code == 409 and r.json()["detail"] == "Publish first"
    sched_client.post(f"/api/schedule/{NEXT}/publish")
    r = sched_client.get(f"/api/schedule/{NEXT}/helpers/4").json()
    assert (r["first"], r["last"]) == (2, 7)
    assert [(p["name"], p["first"], p["last"]) for p in r["people"]] == [("bo", 2, 7), ("cy", 2, 5)]
    r = sched_client.get(f"/api/schedule/{NEXT}/helpers/30")
    assert r.status_code == 409 and r.json()["detail"] == "That slot is full"


def test_text_free_students(sched_client, db, gap, sent):
    sched_client.post(f"/api/schedule/{NEXT}/publish")
    sent.clear()
    r = sched_client.post(f"/api/schedule/{NEXT}/text", json={"first": 2, "last": 7, "user_ids": [gap["bo"], gap["dee"]]})
    assert r.json() == {"sent": 1}  # Cy not ticked; Dee ticked but not free
    assert sent == [("8065550111", "Ceasar needs help Mon Dec 21, 9:00–12:00. First to pick it up gets it: http://localhost:3020/my-shifts")]


def test_published_before_snapshots_uses_live(sched_client, db):
    from app.models import now
    from app.schedule import free_for_week

    [u] = add_sas(db, 1)
    db.add(Schedule(week=NEXT, published_at=now()))  # published before snapshots existed
    db.commit()
    assert free_for_week(db, NEXT)[u] == ALL


def test_publish_twice_refused(sched_client, db, sent):
    from app.schedule import free_for_week

    [u] = add_sas(db, 1)
    signed_up(db, "ana", "8065550101")
    sched_client.get(f"/api/schedule/{NEXT}")
    sched_client.post(f"/api/schedule/{NEXT}/publish")
    db.scalars(select(FreeHours).where(FreeHours.user_id == u)).one().slots = NONE
    db.commit()
    r = sched_client.post(f"/api/schedule/{NEXT}/publish")  # a stale tab, or a double click
    assert r.status_code == 409 and r.json()["detail"] == "Already published"
    assert len(sent) == 1  # nobody texted twice
    assert free_for_week(db, NEXT)[u] == ALL  # snapshot not retaken
