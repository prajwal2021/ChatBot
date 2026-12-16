"""Retiring a subject: the chatbot is told what was retired, and the release page lists articles on the same subject
that are still published."""
from __future__ import annotations

from conftest import needs_db

pytestmark = needs_db


def test_retire_followup_finds_the_rest_of_the_subject(env):
    from app.models import SnArticle, SnCategory
    s, bot, sn = env
    nav = SnCategory(chatbot_id=bot.id, sys_id="n" * 32, name="Blackboard Support", path="Blackboard Support")
    mgmt = SnCategory(chatbot_id=bot.id, sys_id="m" * 32, name="Course Management", path="Course Management")
    s.add_all([nav, mgmt]); s.flush()
    mk = lambda n, t, c: SnArticle(chatbot_id=bot.id, status="published", number=n, title=t, content="x", sn_content="x", category_id=c.id)  # noqa: E731
    rows = [mk("KB1", "Courses in Blackboard Ultra Base Navigation", nav), mk("KB2", "Grades in Blackboard Ultra Base Navigation", nav),
            mk("KB3", "Blackboard: Course Copy", mgmt), mk("KB4", "Login to Blackboard", mgmt),
            mk("KB5", "Canvas - Course Copy", mgmt), mk("KB6", "Canvas - Grades", mgmt)]
    s.add_all(rows); s.commit()
    assert sn.retire_followup(s, bot) == {"retired": 0, "subject": [], "still_published": []}
    for a in rows[:2]:
        sn.suggest_retire(s, a, "Pat"); sn.retire(s, a, "Pat")
    s.commit()
    got = sn.retire_followup(s, bot)
    assert got["retired"] == 2 and "blackboard" in got["subject"] and "grades" not in got["subject"]
    assert [x["number"] for x in got["still_published"]] == ["KB3", "KB4"]        # the rest of Blackboard, not Canvas
    assert got["still_published"][0]["category"] == "Course Management"
    for a in rows[2:4]:
        sn.suggest_retire(s, a, "Pat"); sn.retire(s, a, "Pat")
    s.commit()
    assert sn.retire_followup(s, bot)["still_published"] == []
