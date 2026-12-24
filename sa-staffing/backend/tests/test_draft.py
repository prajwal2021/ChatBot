"""The draft rules, tested without a database: free hours in, (slot, user id) pairs out."""
from collections import Counter

from app.draft import Rules, draft
from app.free import with_normal

ALL, NONE = "1" * 90, "0" * 90


def day_span(day: int, a: int, b: int) -> str:
    """Free only on that day's slots a..b-1 (slot 0 = 8:00)."""
    return "".join("1" if day * 18 + a <= i < day * 18 + b else "0" for i in range(90))


def people(n: int, slots: str = ALL) -> tuple[dict[int, str], dict[int, str]]:
    """n students with the same free hours, ids 1..n, names S01..Snn."""
    return {i: slots for i in range(1, n + 1)}, {i: f"S{i:02d}" for i in range(1, n + 1)}


def per_slot(r: set[tuple[int, int]]) -> Counter:
    return Counter(s for s, _ in r)


def check_rules(r: set[tuple[int, int]], free: dict[int, str], rules: Rules = Rules()) -> None:
    """Every draft must keep every rule."""
    assert all(free[u][s] == "1" for s, u in r), "only free slots"
    assert all(n <= rules.need for n in per_slot(r).values()), "at most `need` per slot"
    for uid in free:
        mine = sorted(s for s, u in r if u == uid)
        assert len(mine) <= rules.cap_slots, "weekly cap"
        runs: list[list[int]] = []
        for s in mine:
            if runs and s == runs[-1][-1] + 1 and s // 18 == runs[-1][-1] // 18:
                runs[-1].append(s)
            else:
                runs.append([s])
        assert all(rules.min_slots <= len(run) <= rules.max_slots for run in runs), "shift length"
        for a, b in zip(runs, runs[1:]):
            if a[-1] // 18 == b[0] // 18:
                assert b[0] - a[-1] - 1 >= rules.gap_slots, "gap between shifts on the same day"


def test_with_normal():
    assert with_normal("-1" + "0" * 88, "01" + "1" * 88) == "01" + "0" * 88


def test_fills_exactly_seven():
    free, names = people(21)
    r = draft(free, names)
    check_rules(r, free)
    assert len(per_slot(r)) == 90 and all(n == 7 for n in per_slot(r).values())


def test_max_shift_and_gap():
    free, names = people(7, day_span(0, 0, 18))
    r = draft(free, names)
    check_rules(r, free)
    # 8:00-2:00 full, then 6 hours are done and a 1-hour gap is needed, then 3:00-5:00 full
    assert [per_slot(r)[i] for i in range(18)] == [7] * 12 + [0] * 2 + [7] * 4


def test_two_hour_minimum_leaves_slot_short():
    free, names = people(6, day_span(0, 0, 18))
    free[7], names[7] = day_span(0, 0, 3), "Short"  # free only 8:00-9:30
    r = draft(free, names)
    check_rules(r, free)
    assert all(u != 7 for _, u in r)
    assert per_slot(r)[0] == 6  # stays short rather than breaking the 2-hour rule


def test_weekly_cap():
    free, names = people(7)
    r = draft(free, names)
    check_rules(r, free)
    assert all(sum(1 for _, u in r if u == uid) == 40 for uid in free)


def test_fewest_hours_start_first():
    free, names = people(21)
    r = draft(free, names)
    monday = {u for s, u in r if s < 18}
    assert {u for s, u in r if s == 18} == set(free) - monday  # Tuesday 8:00 goes to the 7 with no Monday hours


def test_only_free_slots():
    mornings = "".join("1" if i % 18 < 8 and i < 54 else "0" for i in range(90))  # Mon-Wed 8:00-12:00
    afternoons = "".join("1" if i % 18 >= 8 else "0" for i in range(90))  # every day 12:00-5:00
    free = {i: mornings for i in range(1, 6)} | {i: afternoons for i in range(6, 11)} | {11: ALL, 12: NONE}
    names = {i: f"S{i:02d}" for i in free}
    r = draft(free, names)
    check_rules(r, free)
    assert r and all(u != 12 for _, u in r)


def test_same_input_same_draft():
    free, names = people(21)
    free[3] = day_span(1, 2, 14)
    assert draft(free, names) == draft(dict(reversed(free.items())), names)


def test_custom_rules():
    free, names = people(7, day_span(0, 0, 18))
    rules = Rules(need=3, min_slots=2, max_slots=4, gap_slots=1, cap_slots=6)
    r = draft(free, names, rules)
    check_rules(r, free, rules)
    assert [per_slot(r)[i] for i in range(18)] == [3] * 12 + [2, 3, 1] + [0] * 3  # 42 slots = 7 x 6; someone at the max waits a slot before restarting
