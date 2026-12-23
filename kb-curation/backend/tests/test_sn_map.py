"""Link mapping: each uncovered published article gets the web pages that are its source, and nothing else."""
from __future__ import annotations

import numpy as np
import pytest

from tests.conftest import needs_db

GUIDE = ("How do I curve grades in the Gradebook? Open the Gradebook from Course Navigation. Click the assignment Options menu. "
         "Select the Curve Grades option. Enter the average score for the curve. Click the Curve Grades button to save. "
         "Curving grades cannot be undone once it is applied.")


def test_cited_keeps_source_pages_only():
    from app.sn_map import cited
    text = ("See [the guide](https://community.canvaslms.com/t5/Instructor-Guide/How-do-I-curve/ta-p/975). Watch "
            "https://media.screensteps.com/image.png and https://www.youtube.com/watch?v=1, sign in at "
            "https://texastech.instructure.com/login, read https://www.depts.ttu.edu/k12/fees/. Form: https://www.depts.ttu.edu/k12/form.pdf "
            "Ticket: https://support.k12.ttu.edu/kb?id=1")
    assert cited(text) == ["https://community.canvaslms.com/t5/Instructor-Guide/How-do-I-curve/ta-p/975/", "https://www.depts.ttu.edu/k12/fees/"]


def test_verbatim_share():
    from app.sn_map import verbatim_share
    article = "## Curve grades\n1. Open the Gradebook from Course Navigation.\n2. Click the assignment Options menu.\n" \
              "3. Select the Curve Grades option.\n4. Enter the average score for the curve.\nAsk TTU Online for help with anything else here."
    assert verbatim_share(article, GUIDE) == pytest.approx(0.8)
    assert verbatim_share(article, "Texas Tech University home page. Apply now. Visit campus.") == 0
    assert verbatim_share("Too short.", GUIDE) == 0                      # too little text to say anything


@pytest.fixture()
def mapped(env, monkeypatch):
    from app import ai, personal, sn_map
    from app.models import SnArticle
    s, bot, sn = env
    cat = sn.create_category(s, bot, "Fees", None, "Pat")

    more = (" Students and parents ask the help desk about this often, so the answer here is kept current, complete and in plain "
            "words for everyone who needs it at any time of the year.")

    def art(title, content, status="published", pad=True):
        a = SnArticle(chatbot_id=bot.id, category_id=cat.id, status=status, title=title, content=content + (more if pad else ""), labels=[])
        s.add(a)
        s.flush()
        return a

    monkeypatch.setattr(sn, "public_address", lambda url: True)
    monkeypatch.setattr(sn, "enqueue", lambda *a, **k: True)
    # embeddings by subject word, so the fees page is the closest page to the fees article
    words = ("fee", "calendar", "export", "import")
    monkeypatch.setattr(personal, "embed", lambda texts: [np.array([(w in t.lower()) * 1.0 for w in words] + [0.05], dtype=np.float32)
                                                          for t in texts])
    asked: list[list[str]] = []

    def ask_json(system, user, **k):
        urls = [line.split(": ", 1)[1] for line in user.splitlines() if line.startswith("PAGE ")]
        asked.append(urls)
        def same(u):                              # the fees page for fees, the export guide for exporting
            return "fees" in u or "export-grades" in u
        return {"pages": [{"n": i + 1, "match": "direct" if same(u) else "related",
                           "shared": ["first shared fact", "second shared fact"], "why": "same subject" if same(u) else "a side step"}
                          for i, u in enumerate(urls)]}

    monkeypatch.setattr(ai, "ask_json", ask_json)
    site = [{"url": "https://www.depts.ttu.edu/k12/fees/", "title": "Fees", "text": "Course fee is $150. Refunds within 10 days. " * 12},
            {"url": "https://www.depts.ttu.edu/k12/", "title": "TTU K-12", "text": "Welcome to TTU K-12. Programs, fee information and news. " * 12},
            {"url": "https://www.depts.ttu.edu/k12/calendar/", "title": "Calendar", "text": "The academic calendar lists every term. " * 12}]
    web = {"https://community.canvaslms.com/t5/guide/curve/": {"title": "Curve grades", "text": GUIDE, "final": "https://community.instructure.com/en/kb/articles/1-curve"},
           "https://community.instructure.com/en/instructure/kb/articles/660866-how-do-i-export-grades-in-the-gradebook/":
               {"title": "How do I export grades in the Gradebook?", "text": "Export grades from the Gradebook as a CSV file. " * 8,
                "final": "https://community.instructure.com/en/instructure/kb/articles/660866-how-do-i-export-grades-in-the-gradebook/"},
           "https://community.canvaslms.com/t5/guide/import/ta-p/807/":
               {"title": "How do I import grades in the Gradebook?", "text": "Import grades into the Gradebook from a CSV file. " * 8,
                "final": "https://community.instructure.com/en/instructure/kb/articles/660862-unknown/"},
           "https://community.instructure.com/en/instructure/kb/articles/660862-how-do-i-import-grades-in-the-gradebook/":
               {"title": "How do I import grades in the Gradebook?", "text": "Import grades into the Gradebook from a CSV file. " * 8,
                "final": "https://community.instructure.com/en/instructure/kb/articles/660862-how-do-i-import-grades-in-the-gradebook/"},
           "https://example.org/blog/": {"title": "A blog", "text": "Somebody's notes about grading in general. " * 10, "final": "https://example.org/blog/"}}

    def fetch(url):
        if url not in web:
            raise sn.SnError("The page answered HTTP 404")
        return web[url]

    reader = sn_map.Reader(fetch)
    reader.seed(site)
    return s, bot, sn, sn_map, art, cat, site, reader, asked


@needs_db
def test_plan_links_only_real_sources(mapped):
    s, bot, sn, sn_map, art, cat, site, reader, asked = mapped
    fees = art("Course fees", "Each course has a fee of $150. Refunds are given within 10 days of enrolling.")
    curve = art("Canvas - curve grades", "1. Open the Gradebook from Course Navigation.\n2. Click the assignment Options menu.\n"
                "3. Select the Curve Grades option.\n4. Enter the average score for the curve.\n"
                "See [the guide](https://community.canvaslms.com/t5/guide/curve) and [a blog](https://example.org/blog).")
    internal = art("Password resets - INTERNAL", "Staff reset passwords in the admin tool at https://ttu.focusschoolsoftware.com/admin today.")
    art("Draft about fees", "Fee of $150.", status="draft")                  # not published: not mapped
    s.commit()

    rows = {r["article_id"]: r for r in sn_map.plan(s, bot, site, reader, workers=1)}
    assert set(rows) == {fees.id, curve.id, internal.id}
    # the TTU page that states the article's facts; the home page that only mentions fees is refused by the judge
    assert [x["url"] for x in rows[fees.id]["links"]] == ["https://www.depts.ttu.edu/k12/fees/"]
    assert rows[fees.id]["links"][0]["how"] == "closest site page"
    # the Canvas guide holds the article's own steps: linked at its address after the redirect, without asking the AI;
    # the blog the article also cites shares no facts and is not linked
    assert [x["url"] for x in rows[curve.id]["links"]] == ["https://community.instructure.com/en/kb/articles/1-curve/"]
    assert rows[curve.id]["links"][0]["how"] == "same text"
    assert {(x["url"], x["match"]) for x in rows[curve.id]["seen"]} >= {("https://example.org/blog/", "")}      # another site: never put to the AI
    # nothing public to compare an internal how-to with: left alone, with the reason
    assert rows[internal.id]["links"] == [] and rows[internal.id]["note"]

    assert sn_map.apply(s, bot, list(rows.values())) == 2
    from app.models import SnLink
    links = list(s.query(SnLink).order_by(SnLink.id))
    assert [(l.article_id, l.url) for l in links] == [(fees.id, "https://www.depts.ttu.edu/k12/fees/"),
                                                      (curve.id, "https://community.instructure.com/en/kb/articles/1-curve/")]
    assert all(l.next_run_at is not None and l.created_by == "Link mapping" for l in links)      # due for a first read now
    # a second run finds every mappable article covered, and adds nothing twice
    again = sn_map.plan(s, bot, site, reader, workers=1)
    assert [r["article_id"] for r in again] == [internal.id] and sn_map.apply(s, bot, again) == 0


@needs_db
def test_pinned_page_never_proposes_new_articles(env, monkeypatch):
    """A page linked to one article is only compared with it; a page linked to a category may still bring a new topic."""
    from app.models import SnArticle
    s, bot, sn = env
    cat = sn.create_category(s, bot, "Fees", None, "Pat")
    a = SnArticle(chatbot_id=bot.id, category_id=cat.id, status="published", title="Fees", content="Fee is $150.", labels=[])
    s.add(a)
    s.commit()
    monkeypatch.setattr(sn, "public_address", lambda url: True)
    monkeypatch.setattr(sn, "enqueue", lambda *a, **k: True)
    seen = []
    monkeypatch.setattr(sn.sn_ai, "reconcile", lambda c, u, d, t, articles, audit=False, new_topics=True: seen.append(new_topics) or [])
    for url, article_id in (("https://www.depts.ttu.edu/k12/fees/", a.id), ("https://www.depts.ttu.edu/k12/costs/", None)):
        pages = iter([{"title": "P", "text": "v1", "hash": "h1", "final": url}, {"title": "P", "text": "v2", "hash": "h2", "final": url}])
        monkeypatch.setattr(sn, "_fetch", lambda u, pages=pages: next(pages))
        link = sn.add_link(s, bot, cat.id, url, "Pat", article_id=article_id)
        sn.check_link(link.id)
        sn.check_link(link.id)
    assert seen == [False, True]


def test_new_topics_off_skips_writing_articles(monkeypatch):
    from app import sn_ai
    monkeypatch.setattr(sn_ai, "triage", lambda *a, **k: {"affected": [], "new_topics": [{"title": "Parking", "why": "new"}]})
    monkeypatch.setattr(sn_ai, "write_new", lambda *a, **k: {"title": "Parking", "content": "Park in lot A.", "reason": "new"})
    big = [{"id": i, "title": f"A{i}", "content": "x" * 100} for i in range(6)]
    assert [d["action"] for d in sn_ai.reconcile("Fees", "u", [], "page", big, audit=True)] == ["new"]
    assert sn_ai.reconcile("Fees", "u", [], "page", big, audit=True, new_topics=False) == []


def test_other_sites_are_checked_once_a_day():
    from datetime import datetime, timezone
    from app import servicenow as sn
    utc = lambda *a: datetime(*a, tzinfo=timezone.utc)                    # noqa: E731
    assert sn.is_ttu("https://www.depts.ttu.edu/k12/") and sn.is_ttu("https://ttu.edu/x") and not sn.is_ttu("https://community.instructure.com/en/kb/1")
    assert not sn.is_ttu("https://notttu.edu/") and not sn.is_ttu("https://ttu.edu.example.com/")
    assert sn.next_slot(utc(2026, 12, 3, 15, 1), hourly=False) == utc(2026, 12, 4, 9, 0)      # 9:01 CST -> 3:00 CST tomorrow
    assert sn.next_slot(utc(2026, 12, 3, 8, 59), hourly=False) == utc(2026, 12, 3, 9, 0)      # 2:59 CST -> 3:00 CST today
    assert sn.next_slot(utc(2026, 7, 1, 8, 0), hourly=False) == utc(2026, 7, 2, 8, 0)         # summer: 3:00 CDT is 08:00 UTC


@needs_db
def test_one_page_for_several_articles_of_a_category(mapped, monkeypatch):
    """Two articles of a category with the same source page share one link on the category, which the mapping made:
    both are compared with the page, and it still never proposes a new article."""
    s, bot, sn, sn_map, art, cat, site, reader, asked = mapped
    a = art("Course fees", "Each course has a fee of $150. Refunds are given within 10 days of enrolling.")
    b = art("Fee refunds", "A fee refund is given within 10 days. The course fee is $150 per course.")
    s.commit()
    rows = sn_map.plan(s, bot, site, reader, workers=1)
    assert sn_map.apply(s, bot, rows) == 1
    from app.models import SnLink
    link = s.query(SnLink).one()
    assert (link.article_id, link.url, link.created_by) == (None, "https://www.depts.ttu.edu/k12/fees/", "Link mapping")
    assert sn_map.uncovered(s, bot) == []
    seen = []
    monkeypatch.setattr(sn.sn_ai, "reconcile", lambda c, u, d, t, articles, audit=False, new_topics=True:
                        seen.append((sorted(x["id"] for x in articles), new_topics)) or [])
    pages = iter([{"title": "P", "text": "v1", "hash": "h1", "final": link.url}, {"title": "P", "text": "v2", "hash": "h2", "final": link.url}])
    monkeypatch.setattr(sn, "_fetch", lambda u: next(pages))
    sn.check_link(link.id)
    sn.check_link(link.id)
    assert seen == [(sorted([a.id, b.id]), False)]


@needs_db
def test_daily_page_keeps_its_time_across_checks_and_restarts(env, monkeypatch):
    """A page on another site is due at 3 a.m. after a check, and a server restart does not pull it onto the next hour."""
    from app.models import SnLink, now
    s, bot, sn = env
    cat = sn.create_category(s, bot, "Canvas", None, "Pat")
    monkeypatch.setattr(sn, "public_address", lambda url: True)
    monkeypatch.setattr(sn, "enqueue", lambda *a, **k: True)
    url = "https://community.instructure.com/en/kb/articles/1-curve/"
    monkeypatch.setattr(sn, "_fetch", lambda u: {"title": "P", "text": "v1", "hash": "h1", "final": u})
    guide = sn.add_link(s, bot, cat.id, url, "Pat")
    ttu = sn.add_link(s, bot, cat.id, "https://www.depts.ttu.edu/online/canvas/", "Pat")
    sn.check_link(guide.id)
    sn.check_link(ttu.id)
    s.expire_all()
    daily, hourly = sn.next_slot(now(), hourly=False), sn.next_slot(now())
    assert s.get(SnLink, guide.id).next_run_at == daily and s.get(SnLink, ttu.id).next_run_at == hourly
    monkeypatch.setattr(sn.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})())
    sn.start_background()
    s.expire_all()
    assert s.get(SnLink, guide.id).next_run_at == daily and s.get(SnLink, ttu.id).next_run_at == hourly


GUIDE_PAGE = """<html><body><main><h1>How do I curve grades?</h1><p>Steps.</p></main><nav>
<a href="/en/instructure/kb/articles/660866-how-do-i-export-grades-in-the-gradebook">How do I export grades in the Gradebook?</a>
<a href="/en/instructure/kb/articles/660862-how-do-i-import-grades-in-the-gradebook">How do I import grades in the Gradebook?</a>
<a href="/en/kb/articles/660866-how-do-i-export-grades-in-the-gradebook">How do I export grades in the Gradebook?</a>
<a href="/en/instructure/kb/articles/660900-x">Next</a><a href="/en/discussions/1">A discussion about exporting grades</a>
</nav></body></html>"""


def test_guide_index_lists_a_help_centers_guides(monkeypatch):
    from app import servicenow as sn, sn_map
    monkeypatch.setattr(sn, "public_address", lambda url: True)
    got = []

    def get(url):
        got.append(url)
        return "https://community.instructure.com/en/instructure/kb/articles/1-curve", GUIDE_PAGE

    seeds = ["https://www.depts.ttu.edu/online/canvas/", "https://community.instructure.com/en/kb/articles/1-curve/",
             "https://community.instructure.com/en/kb/articles/2-other/"]
    index = sn_map.guide_index(seeds, get)
    assert got == ["https://community.instructure.com/en/kb/articles/1-curve/"]          # one page per help center; TTU pages are not one
    assert [(g["title"], g["url"]) for g in index] == [
        ("How do I export grades in the Gradebook?", "https://community.instructure.com/en/instructure/kb/articles/660866-how-do-i-export-grades-in-the-gradebook/"),
        ("How do I import grades in the Gradebook?", "https://community.instructure.com/en/instructure/kb/articles/660862-how-do-i-import-grades-in-the-gradebook/")]
    assert sn_map.page_key(index[0]["url"]) == sn_map.page_key("https://community.instructure.com/en/kb/articles/660866-unknown/")
    assert sn_map.task("Canvas - How to export grades") == "How to export grades" and sn_map.task("RaiderCanvas: Rubrics") == "Rubrics"


@needs_db
def test_reworded_article_gets_the_guide_for_its_own_task(mapped, monkeypatch):
    from app import ai
    """An article TTU reworded cites only the guides for its side steps. It is matched with the guide for the same task
    from the help center's list; the guide it cites for a side step is refused, under either of its addresses."""
    s, bot, sn, sn_map, art, cat, site, reader, asked = mapped
    export = art("Canvas - How to export grades in the Gradebook", "Download the grades as a spreadsheet, change them and bring them back with "
                 "[import](https://community.canvaslms.com/t5/guide/import/ta-p/807). Ask TTU Online for help.")
    s.commit()
    index = [{"url": "https://community.instructure.com/en/instructure/kb/articles/660866-how-do-i-export-grades-in-the-gradebook/",
              "title": "How do I export grades in the Gradebook?"},
             {"url": "https://community.instructure.com/en/instructure/kb/articles/660862-how-do-i-import-grades-in-the-gradebook/",
              "title": "How do I import grades in the Gradebook?"}]
    rows = sn_map.plan(s, bot, site, reader, workers=1, index=index)
    assert [(x["url"], x["how"]) for x in rows[0]["links"]] == [
        ("https://community.instructure.com/en/instructure/kb/articles/660866-how-do-i-export-grades-in-the-gradebook/", "the guide for the same task")]
    assert len([u for u in asked[-1] if "660862" in u]) == 1              # the cited guide is judged once, and refused
    assert sn_map.apply(s, bot, rows) == 1 and sn_map.apply(s, bot, rows) == 0
    # an article that is about importing: the guide it cites by its old address is linked under the address the help center lists
    imp = art("Canvas - How to import grades", "Bring grades in from a CSV file, see [import](https://community.canvaslms.com/t5/guide/import/ta-p/807).")
    s.commit()
    monkeypatch.setattr(ai, "ask_json", lambda system, user, **k: {"pages": [{"n": i + 1, "match": "direct" if "660862" in line else "related", "shared": ["a", "b"], "why": ""}
                                                      for i, line in enumerate(l for l in user.splitlines() if l.startswith("PAGE "))]})
    row = next(r for r in sn_map.plan(s, bot, site, reader, workers=1, index=index) if r["article_id"] == imp.id)
    assert [x["url"] for x in row["links"]] == ["https://community.instructure.com/en/instructure/kb/articles/660862-how-do-i-import-grades-in-the-gradebook/"]


@needs_db
def test_own_site_only_and_stub_articles_are_left_alone(mapped):
    """A knowledge base with a site of its own is not matched with another school's pages, and an article that says
    almost nothing is not matched at all (the AI would have to guess)."""
    from app.models import Source
    s, bot, sn, sn_map, art, cat, site, reader, asked = mapped
    stub = art("Fees process", "Fee steps. Step 1: test. Step 2. Step 3.", pad=False)
    fees = art("Course fees", "Each course has a fee of $150. Refunds are given within 10 days of enrolling.")
    s.add(Source(chatbot_id=bot.id, url="https://www.depts.ttu.edu/online/", label="TTU Online"))    # this KB's site: not /k12/
    s.commit()
    rows = {r["article_id"]: r for r in sn_map.plan(s, bot, site, reader, workers=1)}
    assert rows[fees.id]["links"] == [] and rows[fees.id]["looked_at"] == 0          # the K-12 fees page is not its site's page
    assert rows[stub.id]["links"] == [] and asked == []
    s.query(Source).delete()
    s.commit()
    rows = {r["article_id"]: r for r in sn_map.plan(s, bot, site, reader, workers=1)}
    assert [x["url"] for x in rows[fees.id]["links"]] == ["https://www.depts.ttu.edu/k12/fees/"]
    assert rows[stub.id]["links"] == [] and "too little text" in rows[stub.id]["note"] and len(asked) == 1


@needs_db
def test_weekly_run_maps_new_articles_and_remembers_the_rest(mapped, monkeypatch, tmp_path):
    """The weekly run links what it can, remembers the articles that have no source page, and looks at one of those
    again only after it changes. A knowledge base added later is mapped by the same run."""
    from app.models import Chatbot, SnArticle, SnLink
    s, bot, sn, sn_map, art, cat, site, reader, asked = mapped
    monkeypatch.setattr(sn_map, "TRIED", tmp_path / "tried.json")
    monkeypatch.setattr(sn_map, "site_pages", lambda roots: site)
    monkeypatch.setattr(sn_map, "Reader", lambda: reader)
    fees = art("Course fees", "Each course has a fee of $150. Refunds are given within 10 days of enrolling.")
    internal = art("Password resets - INTERNAL", "Staff reset passwords in the admin tool for the student and then confirm by phone.")
    s.commit()
    assert sn_map.run_all(s) == {"k12": {"looked_at": 2, "linked": 1, "added": 1}}
    assert s.query(SnLink).one().article_id == fees.id
    calls = len(asked)
    assert sn_map.run_all(s) == {"k12": {"looked_at": 0, "linked": 0, "added": 0}} and len(asked) == calls   # nothing new: no AI call

    new_kb = Chatbot(key="career-learning-academy", name="Career Learning Academy", description="")
    s.add(new_kb)
    s.flush()
    c2 = sn.create_category(s, new_kb, "Fees", None, "Pat")
    s.add(SnArticle(chatbot_id=new_kb.id, category_id=c2.id, status="published", title="Academy fees", labels=[],
                    content="Each course has a fee of $150. Refunds are given within 10 days of enrolling. " * 4))
    internal.content += " Updated: call the family back the same day."            # changed: looked at again
    s.commit()
    got = sn_map.run_all(s)
    assert got["career-learning-academy"] == {"looked_at": 1, "linked": 1, "added": 1} and got["k12"]["looked_at"] == 1


def test_next_weekly_run():
    from datetime import datetime, timezone
    from app import sn_map
    utc = lambda *a: datetime(*a, tzinfo=timezone.utc)                    # noqa: E731
    assert sn_map.next_run(utc(2026, 12, 23, 3, 0)) == utc(2026, 12, 27, 8, 0)      # a Tuesday night -> Sunday 2:00 CST
    assert sn_map.next_run(utc(2026, 12, 27, 7, 59)) == utc(2026, 12, 27, 8, 0)     # Sunday 1:59 CST -> the same morning
    assert sn_map.next_run(utc(2026, 12, 27, 8, 0)) == utc(2027, 1, 3, 8, 0)        # on the slot -> next week


@needs_db
def test_link_follows_a_guide_that_moved(mapped, monkeypatch):
    """A guide that answers 410 Gone and is listed again under a new address: the link follows it and keeps what it last
    read, so the next check sees the difference between the old page and the new one and hands it to the AI."""
    from app.models import SnLink
    s, bot, sn, sn_map, art, cat, site, reader, asked = mapped
    a = art("Canvas - Manage rubrics in a course", "Open Rubrics from Course Navigation and manage each rubric there.")
    old = "https://community.instructure.com/en/instructure/kb/articles/661099-how-do-i-manage-rubrics-in-a-course/"
    new = "https://community.instructure.com/en/instructure/kb/articles/661106-how-do-i-manage-rubrics-in-a-course/"
    link = sn.add_link(s, bot, cat.id, old, "Link setup", article_id=a.id)
    link.title, link.text, link.content_hash, link.status, link.error = "How do I manage rubrics in a course?", "The old rubrics page.", "h-old", "error", "The page answered HTTP 410"
    down = sn.add_link(s, bot, cat.id, "https://www.depts.ttu.edu/k12/busy/", "Pat")            # only unreachable for now: left alone
    down.status, down.error = "error", "The page answered HTTP 503"
    s.commit()
    index = [{"url": new, "title": "How do I manage rubrics in a course?"}, {"url": old, "title": "How do I manage rubrics in a course?"}]
    reader.pages[new] = {"url": new, "title": "How do I manage rubrics in a course?", "text": "The enhanced rubrics page. " * 10}
    assert sn_map.follow_moved(s, bot, reader, index) == 1
    s.expire_all()
    link = s.get(SnLink, link.id)
    assert (link.url, link.status, link.error, link.article_id) == (new, "pending", None, a.id)
    assert (link.text, link.content_hash) == ("The old rubrics page.", "h-old") and link.next_run_at is not None
    assert s.get(SnLink, down.id).url == "https://www.depts.ttu.edu/k12/busy/"
    seen = []
    monkeypatch.setattr(sn, "_fetch", lambda u: {"title": "How do I manage rubrics in a course?", "text": "The enhanced rubrics page.", "hash": "h-new", "final": u})
    monkeypatch.setattr(sn.sn_ai, "reconcile", lambda c, u, d, t, articles, audit=False, new_topics=True: seen.append((u, [x["id"] for x in articles], d)) or [])
    sn.check_link(link.id)
    assert seen and seen[0][0] == new and seen[0][1] == [a.id] and any(x["t"] == "+" for x in seen[0][2])     # the move is read as a change
    assert sn_map.follow_moved(s, bot, reader, index) == 0
