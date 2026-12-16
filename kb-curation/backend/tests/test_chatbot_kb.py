"""Chatbot KB: reading the chatbot's Word document, linking it to KB Curation, and the changes that flow from a
published article to a review in the Chatbot section."""
from __future__ import annotations

from io import BytesIO

import pytest

from conftest import needs_db


def docx_bytes(entries: list[tuple[str, list]]) -> bytes:
    """A document shaped like the chatbot's: a bold opener line per entry, then its text."""
    from docx import Document

    doc = Document()
    doc.add_paragraph("A cover note that belongs to no entry.")
    for title, body in entries:
        doc.add_paragraph().add_run(f"If asked questions about {title}, answer with").bold = True
        for item in body:
            if isinstance(item, tuple) and item[0] == "h":
                doc.add_paragraph().add_run(item[1]).bold = True
            elif isinstance(item, tuple) and item[0] == "bullet":
                doc.add_paragraph(item[1], style="List Bullet")
            elif isinstance(item, tuple) and item[0] == "step":
                doc.add_paragraph(item[1], style="List Number")
            elif isinstance(item, tuple) and item[0] == "table":
                t = doc.add_table(rows=len(item[1]), cols=len(item[1][0]))
                for r, row in enumerate(item[1]):
                    for c, cell in enumerate(row):
                        t.cell(r, c).text = cell
            else:
                doc.add_paragraph(item)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_parse_document() -> None:
    from app.cb_docx import DocError, parse

    data = docx_bytes([
        ("the Refund Policy", ["Refunds follow these rules.", ("h", "Deadlines"), ("bullet", "No refunds after 30 days."),
                               ("step", "Send a request."), ("step", "Wait for approval."),
                               ("table", [["Fee", "Refundable"], ["Admission", "No"]])]),
        ("Graduate Certificates", ["Short programs for working adults."]),
    ])
    out = parse(data)
    assert [e["title"] for e in out] == ["Refund Policy", "Graduate Certificates"]       # "the " is dropped; the cover note too
    assert out[0]["content"].split("\n") == ["Refunds follow these rules.", "## Deadlines", "- No refunds after 30 days.",
                                             "1. Send a request.", "2. Wait for approval.", "Fee | Refundable", "Admission | No"]
    assert out[1]["position"] == 1
    with pytest.raises(DocError):
        parse(b"not a document")
    with pytest.raises(DocError):
        parse(docx_bytes([]))


def test_merge_delta() -> None:
    from app.chatbot_kb import merge_delta

    old = "## Hours\nOpen 8am to 5pm.\n- Closed Sunday\nCall us."
    entry = "Our office details.\nHours\nOpen 8am to 5pm.\nClosed Sunday\nCall us.\nWe are happy to help."   # same facts, own wording around them
    # a changed line: only that line changes, the entry's own first and last lines stay
    text, kept = merge_delta(entry, old, old.replace("8am to 5pm", "9am to 4pm"))
    assert kept and text.split("\n") == ["Our office details.", "Hours", "Open 9am to 4pm.", "Closed Sunday", "Call us.", "We are happy to help."]
    # an added line goes after the line it followed; a removed line goes
    text, kept = merge_delta(entry, old, old.replace("- Closed Sunday", "- Closed Sunday\n- Closed on holidays"))
    assert kept and text.split("\n")[3:5] == ["Closed Sunday", "- Closed on holidays"]
    text, kept = merge_delta(entry, old, old.replace("\n- Closed Sunday", ""))
    assert kept and "Closed Sunday" not in text
    # the changed passage is not in the entry (it drifted): the article's text is proposed whole
    new = old.replace("Call us.", "Email us.")
    assert merge_delta("Completely different wording.", old, new) == (new, False)
    assert merge_delta(entry, None, new) == (new, False)


pytestmark_db = needs_db


@pytest.fixture()
def kb(env):
    """Finance > Refunds with a published refund article; a chatbot document with that article and one other entry."""
    from app import chatbot_kb as cb
    from app.models import SnArticle, SnCategory

    s, bot, sn = env
    fin = SnCategory(chatbot_id=bot.id, sys_id="f" * 32, name="Finance", path="Finance")
    s.add(fin)
    s.flush()
    ref = SnCategory(chatbot_id=bot.id, sys_id="r" * 32, parent_id=fin.id, name="Refunds", path="Finance > Refunds")
    s.add(ref)
    s.flush()
    art = SnArticle(chatbot_id=bot.id, status="published", number="KB1", category_id=ref.id, title="Refund Policy",
                    content="## Deadlines\n- No refunds after 30 days.\n![shot](sn-asset:" + "a" * 32 + ")\nFees are not refundable.", sn_content="x")
    s.add(art)
    s.commit()
    doc = docx_bytes([("the Refund Policy", ["Here is our policy.", ("h", "Deadlines"), ("bullet", "No refunds after 30 days."), "Fees are not refundable."]),
                      ("Graduate Certificates", ["Short programs."])])
    stats = cb.import_document(s, bot, doc, "Pat")
    return {"s": s, "bot": bot, "sn": sn, "cb": cb, "fin": fin, "ref": ref, "art": art, "stats": stats}


def _publish_change(kb, article, title: str, content: str, who: str = "Pat") -> None:
    """A reviewer publishes a change to an article in KB Curation."""
    article.p_title, article.p_content, article.p_category_id, article.p_stage = title, content, article.category_id, "review"
    kb["sn"].publish_article(kb["s"], article, who)
    kb["s"].commit()


@needs_db
def test_import_links_entries_and_categories(kb) -> None:
    from app.models import CbCategory, CbEntry

    s, bot = kb["s"], kb["bot"]
    assert kb["stats"] == {"entries": 2, "matched": 1, "matched_close": 0, "grouped_by_ai": 0, "unlinked": 1, "categories": 2}
    entries = {e.title: e for e in s.query(CbEntry).all()}
    cats = {c.id: c for c in s.query(CbCategory).all()}
    refund = entries["Refund Policy"]
    assert refund.sn_article_id == kb["art"].id and refund.match == "exact" and refund.status == "live"
    assert cats[refund.category_id].name == "Finance > Refunds" and cats[refund.category_id].sn_category_ids == [kb["ref"].id]
    assert "sn-asset" not in refund.synced_content                       # the chatbot KB is text only
    other = entries["Graduate Certificates"]
    assert other.sn_article_id is None and cats[other.category_id].origin == "document" and cats[other.category_id].sn_category_ids == []
    assert kb["cb"].waiting(s, bot.id) == 0                              # in step as of the import: nothing to review
    with pytest.raises(kb["cb"].CbError):
        kb["cb"].import_document(s, bot, docx_bytes([("X", ["y"])]), "Pat")


@needs_db
def test_published_change_becomes_a_review_and_keeps_the_entrys_wording(kb) -> None:
    from app.models import CbEntry

    s, bot, cb, art = kb["s"], kb["bot"], kb["cb"], kb["art"]
    _publish_change(kb, art, "Refund Policy", art.content.replace("30 days", "14 days"))
    e = s.query(CbEntry).filter_by(sn_article_id=art.id).one()
    assert e.p_kind == "update" and cb.waiting(s, bot.id) == 1
    assert e.content.count("30 days") == 1                               # nothing changes until someone approves
    assert e.p_content.split("\n") == ["Here is our policy.", "## Deadlines", "- No refunds after 14 days.", "Fees are not refundable."]
    cb.approve(s, e, "Sam")
    assert e.p_kind is None and "14 days" in e.content and e.revision == 1 and e.reviewer == "Sam"
    assert cb.sync_all(s, bot, "Sam")["proposals"] == 0                  # caught up
    # turning a change down: not proposed again until the article changes again
    _publish_change(kb, art, "Refund Policy", art.content.replace("14 days", "7 days"))
    cb.reject(s, e, "Sam")
    assert "14 days" in e.content and cb.sync_all(s, bot, "Sam")["proposals"] == 0
    _publish_change(kb, art, "Refund Policy", art.content.replace("Fees are not", "Most fees are not"))
    assert e.p_kind == "update" and "Most fees" in e.p_content


@needs_db
def test_new_retired_and_internal_articles(kb) -> None:
    from app.models import CbCategory, CbEntry, SnArticle

    s, bot, cb, sn = kb["s"], kb["bot"], kb["cb"], kb["sn"]
    new = SnArticle(chatbot_id=bot.id, status="review", category_id=kb["ref"].id, p_title="Late fees", p_content="Late fees apply after the due date.",
                    p_category_id=kb["ref"].id, p_kind="written")
    secret = SnArticle(chatbot_id=bot.id, status="review", category_id=kb["ref"].id, p_title="Staff notes", p_content="For staff.",
                       p_category_id=kb["ref"].id, p_kind="written", labels=["Internal only"])
    s.add_all([new, secret])
    s.commit()
    for a in (new, secret):
        sn.publish_article(s, a, "Pat")
    s.commit()
    assert s.query(CbEntry).filter_by(sn_article_id=secret.id).count() == 0          # staff-only articles are never offered
    e = s.query(CbEntry).filter_by(sn_article_id=new.id).one()
    assert e.status == "proposed" and e.p_kind == "new"
    assert s.get(CbCategory, e.category_id).name == "Finance > Refunds"                # filed where its category is linked
    assert [i["title"] for i in cb.live_items(s, bot)] == ["Refund Policy", "Graduate Certificates"]   # not in the KB yet
    cb.approve(s, e, "Sam")
    assert e.status == "live" and e.content == "Late fees apply after the due date."
    # retiring the article proposes removing the entry; keeping it instead cuts the link
    new.status = "pending_retirement"
    sn.retire(s, new, "Pat")
    s.commit()
    assert e.p_kind == "remove" and e.status == "live"
    cb.reject(s, e, "Sam")
    assert e.status == "live" and e.sn_article_id is None
    # and approving a removal takes it out of the chatbot KB
    kb["art"].status = "pending_retirement"
    sn.retire(s, kb["art"], "Pat")
    s.commit()
    old = s.query(CbEntry).filter_by(sn_article_id=kb["art"].id).one()
    cb.approve(s, old, "Sam")
    assert old.status == "removed" and "Refund Policy" not in [i["title"] for i in cb.live_items(s, bot)]


@needs_db
def test_publish_keeps_numbered_versions(kb) -> None:
    s, bot, cb = kb["s"], kb["bot"], kb["cb"]
    v1 = cb.publish_version(s, bot, "First", "Pat")
    assert v1.number == 1 and v1.stats == {"added": 2, "modified": 0, "removed": 0, "total": 2}
    with pytest.raises(cb.CbError):
        cb.publish_version(s, bot, "", "Pat")
    _publish_change(kb, kb["art"], "Refund Policy", kb["art"].content.replace("30 days", "14 days"))
    from app.models import CbEntry
    cb.approve(s, s.query(CbEntry).filter_by(sn_article_id=kb["art"].id).one(), "Sam")
    d = cb.draft(s, bot)
    assert d["counts"] == {"added": 0, "modified": 1, "removed": 0} and d["next_version"] == 2


@needs_db
def test_routes_and_access(kb, env) -> None:
    from fastapi.testclient import TestClient

    from app.db import get_db
    from app.main import app
    from app.models import User
    from app.users import current_user

    as_user = lambda **kw: app.dependency_overrides.__setitem__(current_user, lambda: User(password_hash="x", **kw))
    app.dependency_overrides[get_db] = lambda: env[0]
    c, base = TestClient(app), "/api/chatbots/k12/chatbot"
    try:
        as_user(id=1, name="Admin", is_admin=True, kb_ids=[], cat_ids=[])
        o = c.get(f"{base}/overview").json()
        assert o["entries"] == 2 and o["follows_article"] == 1 and o["waiting"] == 0 and o["categories"] == 2
        cats = c.get(f"{base}/categories").json()["categories"]
        assert [x["name"] for x in cats] == ["Finance > Refunds", "Other (from the chatbot document)"]
        other = cats[1]
        r = c.patch(f"{base}/categories/{other['id']}", json={"sn_category_ids": [kb["fin"].id, 999999]})
        assert r.status_code == 200 and [l["path"] for l in r.json()["links"]] == ["Finance"] and r.json()["linked_by"] == "Admin"
        assert len(c.get(f"{base}/entries").json()) == 2 and c.get(f"{base}/entries?view=review").json() == []
        assert c.post(f"{base}/import", content=b"nope").status_code == 400
        assert c.post(f"{base}/publish", json={"note": "v1"}).json()["number"] == 1
        assert c.get(f"{base}/export?format=md").status_code == 200 and c.get(f"{base}/export?format=docx").content[:2] == b"PK"
        assert [b["cb_waiting"] for b in c.get("/api/chatbots").json()] == [0]
        # a reviewer with the whole KB can review but not publish or import; a category-only user can't open the section
        as_user(id=2, name="Rev", is_admin=False, kb_ids=[kb["bot"].id], cat_ids=[])
        assert c.get(f"{base}/entries").status_code == 200 and c.post(f"{base}/publish", json={}).status_code == 403
        assert c.post(f"{base}/import", content=b"PK").status_code == 403
        as_user(id=3, name="Fin", is_admin=False, kb_ids=[], cat_ids=[kb["fin"].id])
        assert c.get(f"{base}/overview").status_code == 403
        as_user(id=4, name="Out", is_admin=False, kb_ids=[], cat_ids=[])
        assert c.get(f"{base}/overview").status_code == 404
    finally:
        app.dependency_overrides.clear()


@needs_db
def test_direct_edit_and_document_sync(kb) -> None:
    from app.models import CbEntry

    s, bot, cb = kb["s"], kb["bot"], kb["cb"]
    v1 = cb.publish_version(s, bot, "First", "Pat")
    refund = s.query(CbEntry).filter_by(title="Refund Policy").one()
    # a person edits an entry on the page: no review, but it waits for the next version
    cb.edit_entry(s, refund, "Refund Policy", refund.content + "\nAsk us if unsure.", "Sam")
    assert refund.revision == 1 and refund.p_kind is None and cb.unpublished(s, bot) == 1
    # the chatbot's document changes: one entry edited, one retitled, one added, and it all goes in and is published
    doc = docx_bytes([("the Refund Policy", ["Here is our policy.", ("h", "Deadlines"), ("bullet", "No refunds after 21 days."), "Fees are not refundable."]),
                      ("Graduate Certificate Programs", ["Short programs."]),
                      ("Parking", ["Park in lot R."])])
    st = cb.sync_document(s, bot, doc)
    assert (st["updated"], st["added"], st["removed"]) == (2, 1, 0) and st["version"] == v1.number + 1
    s.refresh(refund)
    assert "21 days" in refund.content and "Ask us if unsure." in refund.content      # the document's change and the person's edit both kept
    titles = sorted(i["title"] for i in cb.live_items(s, bot))
    assert titles == ["Graduate Certificate Programs", "Parking", "Refund Policy"] and cb.waiting(s, bot.id) == 0
    assert cb.sync_document(s, bot, doc) == {"updated": 0, "added": 0, "removed": 0, "restored": 0}   # same document: nothing to do
    # an entry dropped from the document leaves the chatbot KB; one added from KB Curation is not touched
    extra = CbEntry(chatbot_id=bot.id, status="live", title="From KB Curation", content="x", match="new")
    s.add(extra)
    s.commit()
    st = cb.sync_document(s, bot, docx_bytes([("the Refund Policy", ["Here is our policy."])]))
    assert st["removed"] == 2 and extra.status == "live"
    assert sorted(i["title"] for i in cb.live_items(s, bot)) == ["From KB Curation", "Refund Policy"]


@needs_db
def test_feed_for_the_live_chatbot(kb, env, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from app import cb_api, chatbot_kb
    from app.cb_docx import parse
    from app.db import get_db
    from app.main import app
    from app.models import User
    from app.users import current_user

    s, bot, cb = kb["s"], kb["bot"], kb["cb"]
    app.dependency_overrides[get_db] = lambda: env[0]
    app.dependency_overrides[current_user] = lambda: User(id=1, name="Admin", password_hash="x", is_admin=True, kb_ids=[], cat_ids=[])
    c = TestClient(app)
    try:
        assert c.get("/api/chatbot-feed/k12").status_code == 403                      # no token configured: the feed does not exist
        monkeypatch.setattr(cb_api, "CHATBOT_FEED_TOKEN", "t0ken")
        monkeypatch.setattr(chatbot_kb, "CHATBOT_FEED_TOKEN", "t0ken")
        h = {"X-Feed-Token": "t0ken"}
        assert c.get("/api/chatbot-feed/k12", headers={"X-Feed-Token": "nope"}).status_code == 403
        assert c.get("/api/chatbot-feed/k12", headers=h).json()["enabled"] is False
        assert c.put("/api/chatbots/k12/chatbot/feed", json={"on": True}).status_code == 400   # nothing published yet
        cb.publish_version(s, bot, "First", "Pat")
        assert c.get("/api/chatbot-feed/k12/document", headers=h).status_code == 409   # published, but the switch is off
        assert c.put("/api/chatbots/k12/chatbot/feed", json={"on": True}).json()["feed_on"] is True
        st = c.get("/api/chatbot-feed/k12", headers=h).json()
        assert st["enabled"] is True and st["version"] == 1 and st["entries"] == 2
        doc = c.get("/api/chatbot-feed/k12/document", headers=h)
        assert doc.status_code == 200 and doc.headers["x-kb-version"] == "1"
        back = parse(doc.content)                                                      # the chatbot gets every entry, text unchanged
        assert [e["title"] for e in back] == ["Refund Policy", "Graduate Certificates"]
        assert "No refunds after 30 days." in back[0]["content"]
        ho = c.post("/api/chatbot-feed/k12/handoff", headers=h, json={"question": "When do refunds end?", "name": "Dana", "log_id": "L1",
                    "conversation": [{"role": "user", "content": "When do refunds end?"}, {"role": "assistant", "content": "I don't know."}]}).json()
        assert ho["ref"].startswith("K12-") and ho["url"] is None                      # a request in the SMEs' inbox; no support site here
        row = next(x for x in c.get("/api/chatbots/k12/feedback").json()["items"] if x["ref"] == ho["ref"])
        assert row["kind"] == "request" and row["topic"] == "From the chatbot" and "Chatbot: I don't know." in row["body"]
        assert "L1" not in row["body"]                                                  # the log id is kept, not shown
        again = c.post("/api/chatbot-feed/k12/handoff", headers=h, json={"question": "When do refunds end?", "log_id": "L1"}).json()
        assert again["ref"] == ho["ref"]                                                 # one case per answer
        ids = c.post("/api/chatbot-feed/k12/handoff", headers=h, json={"question": "My R-number is R11223344, SSN 123-45-6789, refund?",
                     "log_id": "L2"}).json()
        body = next(x for x in c.get("/api/chatbots/k12/feedback").json()["items"] if x["ref"] == ids["ref"])["body"]
        assert "R11223344" not in body and "123-45-6789" not in body and body.count("[number removed]") == 2
        assert c.post("/api/chatbot-feed/k12/handoff", json={"question": "x y z"}).status_code == 403
        secs = c.get("/api/chatbot-feed/k12/sections", headers=h).json()                # which article each block came from
        assert secs["version"] == 1 and [x["title"] for x in secs["sections"]] == ["Refund Policy", "Graduate Certificates"]
        assert secs["sections"][0]["opener"].startswith("If asked questions about") and "article_id" in secs["sections"][0]
        # the chatbot reloads when the file's hash changes, so the same version must always be the same bytes
        import zipfile
        from io import BytesIO
        assert c.get("/api/chatbot-feed/k12/document", headers=h).content == doc.content
        assert {i.date_time for i in zipfile.ZipFile(BytesIO(doc.content)).infolist()} == {(1980, 1, 1, 0, 0, 0)}
        assert c.put("/api/chatbots/k12/chatbot/feed", json={"on": False}).json()["feed_on"] is False
        assert c.get("/api/chatbot-feed/k12", headers=h).json()["enabled"] is False
    finally:
        app.dependency_overrides.clear()


def test_direct_chatbot_reads_the_release(kb, env, monkeypatch) -> None:
    """A chatbot with direct_feed has no chatbot KB of its own: the feed serves the latest release, published
    articles only, never Internal only, text only."""
    from fastapi.testclient import TestClient

    from app import cb_api, chatbot_kb
    from app.cb_docx import parse
    from app.db import get_db
    from app.main import app
    from app.models import CbEntry, Chatbot, SnArticle, User
    from app.users import current_user

    s, sn = kb["s"], kb["sn"]
    lms = Chatbot(key="lms", name="Learning Management System", description="", direct_feed=True)
    s.add(lms)
    s.flush()
    rows = {n: SnArticle(chatbot_id=lms.id, status=st, number=n, title=t, content=c, labels=fl, sn_content="x")
            for n, st, t, c, fl in [("KB10", "published", "Submit an assignment", "1. Open Assignments.\n![shot](sn-asset:" + "b" * 32 + ")\n2. Select Submit.", []),
                                    ("KB11", "published", "Agent notes", "For staff.", ["Internal only"]),
                                    ("KB12", "retired", "Old tool", "Gone.", []),
                                    ("KB13", "pending_retirement", "Blackboard login", "Still valid.", []),
                                    ("KB14", "draft", "Not ready", None, [])]}
    s.add_all(rows.values())
    s.commit()
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: User(id=1, name="Admin", password_hash="x", is_admin=True, kb_ids=[], cat_ids=[])
    monkeypatch.setattr(cb_api, "CHATBOT_FEED_TOKEN", "t0ken")
    monkeypatch.setattr(chatbot_kb, "CHATBOT_FEED_TOKEN", "t0ken")
    c, h = TestClient(app), {"X-Feed-Token": "t0ken"}
    try:
        assert [b for b in c.get("/api/chatbots").json() if b["key"] == "lms"][0]["direct_feed"] is True
        assert c.put("/api/chatbots/lms/chatbot/feed", json={"on": True}).status_code == 400      # nothing released yet
        sn.publish_version(s, lms, "First", "Pat")
        st = c.put("/api/chatbots/lms/chatbot/feed", json={"on": True}).json()
        assert st["direct"] is True and st["feed_on"] is True and st["version"] == 1 and st["entries"] == 2
        assert c.get("/api/chatbots/lms/chatbot/feed").json()["entries"] == 2
        page = c.get("/api/chatbots/lms/chatbot/direct").json()                                   # the Chatbot KB page shows the same two
        assert page["total"] == 2 and page["release"]["number"] == 1 and page["state"]["feed_on"] is True
        assert sorted(e["number"] for e in page["entries"]) == ["KB10", "KB13"]
        assert [e["number"] for e in c.get("/api/chatbots/lms/chatbot/direct", params={"q": "blackboard"}).json()["entries"]] == ["KB13"]
        inside = c.get("/api/chatbots/lms/chatbot/direct", params={"audience": "internal"}).json()   # kept from the chatbot
        assert [e["number"] for e in inside["entries"]] == ["KB11"] and inside["external"] == 2 and inside["internal"] == 1
        assert len(c.get("/api/chatbots/lms/chatbot/direct", params={"audience": "all"}).json()["entries"]) == 3
        nums = lambda a: {x["number"] for x in c.get("/api/chatbots/lms/servicenow/articles", params={"status": "published", "audience": a}).json()["articles"]}
        assert nums("internal") == {"KB11"} and nums("external") == {"KB10"}
        assert parse(c.get("/api/chatbots/lms/chatbot/direct/document").content)
        assert c.get("/api/chatbots/k12/chatbot/direct").status_code == 404
        info = c.get("/api/chatbot-feed/lms", headers=h).json()
        assert info["enabled"] is True and info["version"] == 1 and info["entries"] == 2 and info["filename"] == "lms-kb.docx"
        doc = c.get("/api/chatbot-feed/lms/document", headers=h)
        back = parse(doc.content)
        articles = [e for e in back if "was retired" not in e["content"]]
        assert sorted(e["title"] for e in articles) == ["Blackboard login", "Submit an assignment"]  # no internal, retired or draft
        gone = [e for e in back if "was retired" in e["content"]]                                   # a retired one is a notice
        assert [e["title"] for e in gone] == ["Old tool"] and "Gone." not in gone[0]["content"]
        secs = c.get("/api/chatbot-feed/lms/sections", headers=h).json()["sections"]                 # the map has the same blocks
        assert [x["title"] for x in secs] == [e["title"] for e in back] and secs[-1].get("retired") is True
        text = [e for e in back if e["title"] == "Submit an assignment"][0]["content"]
        assert "Open Assignments." in text and "sn-asset" not in text
        assert c.get("/api/chatbot-feed/lms/document", headers=h).content == doc.content            # same release, same bytes
        # publishing an article proposes nothing for a chatbot KB that doesn't exist
        a = rows["KB10"]
        sn.edit(s, a, "Pat", content="1. Open Assignments.\n2. Select Submit.\n3. Done.")
        sn.send_for_review(s, a, "Pat")
        sn.publish_article(s, a, "Lee")
        s.commit()
        assert s.query(CbEntry).filter(CbEntry.chatbot_id == lms.id).count() == 0
        assert "3. Done." not in parse(c.get("/api/chatbot-feed/lms/document", headers=h).content)[1]["content"] + parse(c.get("/api/chatbot-feed/lms/document", headers=h).content)[0]["content"]
        sn.publish_version(s, lms, "Second", "Pat")                                                 # reaches the chatbot with the release
        assert c.get("/api/chatbot-feed/lms", headers=h).json()["version"] == 2
        assert any("Done." in e["content"] for e in parse(c.get("/api/chatbot-feed/lms/document", headers=h).content))
        assert c.get("/api/chatbots/lms/home").json()["chatbot"]["direct"] is True
    finally:
        app.dependency_overrides.clear()


def test_copy_a_category_into_its_own_chatbot(kb) -> None:
    from app.models import Chatbot, SnArticle, SnCategory, SnLink
    from app.sn_copy import copy_subtree

    s, bot = kb["s"], kb["bot"]
    s.add(SnLink(chatbot_id=bot.id, category_id=kb["ref"].id, article_id=kb["art"].id, url="https://www.ttu.edu/refunds", status="ok", text="page", content_hash="h"))
    lms = Chatbot(key="lms", name="Learning Management System", description="", direct_feed=True)
    s.add(lms)
    s.commit()
    assert copy_subtree(s, bot, "f" * 32, lms, "Pat") == {"categories": 1, "articles": 1, "articles_skipped": 0, "links": 1}
    cat = s.query(SnCategory).filter_by(chatbot_id=lms.id).one()
    assert (cat.name, cat.path, cat.parent_id, cat.sys_id) == ("Refunds", "Refunds", None, "r" * 32)   # the root's children become the top level
    a = s.query(SnArticle).filter_by(chatbot_id=lms.id).one()
    assert (a.title, a.status, a.number, a.category_id) == ("Refund Policy", "published", "KB1", cat.id) and a.content == kb["art"].content
    link = s.query(SnLink).filter_by(chatbot_id=lms.id).one()
    assert link.article_id == a.id and link.text == "page"
    assert s.query(SnArticle).filter_by(chatbot_id=bot.id).count() == 1                                  # the source is untouched
    assert copy_subtree(s, bot, "f" * 32, lms, "Pat") == {"categories": 0, "articles": 0, "articles_skipped": 1, "links": 0}
