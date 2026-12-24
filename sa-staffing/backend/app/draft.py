"""The suggested schedule: who works which half hour, from everyone's free hours.

Only a suggestion: the rules here limit the draft, never Ceasar's own edits."""
from __future__ import annotations

from dataclasses import dataclass

PER_DAY = 18  # half hours from 8 AM to 5 PM


@dataclass(frozen=True)
class Rules:
    """The draft rules, in half-hour slots. The defaults; Ceasar can change them (saved in draft_rules)."""

    need: int = 7  # people per slot
    min_slots: int = 4  # shortest shift: 2 hours
    max_slots: int = 12  # longest shift: 6 hours
    gap_slots: int = 2  # 1 hour between two shifts on the same day
    cap_slots: int = 40  # 20 hours a week (TTU's limit for student workers in fall and spring)


def draft(free: dict[int, str], names: dict[int, str], rules: Rules = Rules()) -> set[tuple[int, int]]:
    """(slot, user id) pairs for one week. `free` maps user id to 90 slots of "0"/"1", already merged with the normal week.

    Greedy, slot by slot. Each slot takes, in this order, until it has `need`:
    people who must continue (shift under the minimum), people who can continue (fewer handoffs),
    then new starters who fit a full minimum shift. Fewest hours this week first; names break ties,
    so the same free hours always give the same draft. A slot nobody can fill under the rules stays short."""
    by_name = {u: (names.get(u, ""), u) for u in free}
    week = dict.fromkeys(free, 0)  # slots so far this week

    def fewest(u: int) -> tuple:
        return week[u], by_name[u]

    out: set[tuple[int, int]] = set()
    for day in range(5):
        shift: dict[int, int] = {}  # people on the previous slot -> how long their shift is so far
        ended: dict[int, int] = {}  # when each person's last shift today ended
        for n in range(PER_DAY):
            i = day * PER_DAY + n
            must = sorted((u for u, k in shift.items() if k < rules.min_slots), key=fewest)
            keep = sorted((u for u, k in shift.items()
                           if rules.min_slots <= k < rules.max_slots and free[u][i] == "1" and week[u] < rules.cap_slots),
                          key=fewest)
            start = sorted((u for u in free
                            if u not in shift
                            and n + rules.min_slots <= PER_DAY and "0" not in free[u][i:i + rules.min_slots]
                            and rules.cap_slots - week[u] >= rules.min_slots
                            and n - ended.get(u, -rules.gap_slots) >= rules.gap_slots), key=fewest)
            picked = (must + keep + start)[:rules.need]  # must never exceeds need: at most `need` were on the slot before
            for u in shift.keys() - set(picked):
                ended[u] = n
            shift = {u: shift.get(u, 0) + 1 for u in picked}
            for u in picked:
                week[u] += 1
                out.add((i, u))
    return out
