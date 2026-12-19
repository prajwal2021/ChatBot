"""Personal KB phase 5: Studio documents saved as notes, chat exports (Markdown, Word), read-only share links."""
from __future__ import annotations

import io

from conftest import needs_db


@needs_db
def test_studio_export_and_share(env, monkeypatch, tmp_path) -> None:
    from docx import Document
    from fastapi.testclient import TestClient

    from app import ai, personal as pk
    from app.db import get_db
    from app.main import app
    from app.models import PkChat, PkMessage, PkSource, User
    from app.users import current_user

    s = env[0]
    pat, lee = User(name="Pat", password_hash="x", personal_kb=True), User(name="Lee", password_hash="x", personal_kb=True)
    s.add_all([pat, lee])
    s.commit()
    who = {"u": pat}
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: who["u"]
    monkeypatch.setattr(pk, "start", lambda *a, **k: None)
    monkeypatch.setattr(pk, "DATA_DIR", tmp_path)
    monkeypatch.setattr(ai, "enabled", lambda: True)
    seen = {}

    def fake_ask(system, messages, **kw):
        seen.update(system=system, ask=messages[-1]["content"], kw=kw)
        return "# Leave at a glance\n\n- Staff get **12 days** [Leave policy 2025]."
    monkeypatch.setattr(ai, "ask", fake_ask)
    c = TestClient(app)
    try:
        pid = c.post("/api/personal/projects", json={"name": "Handbook", "instructions": "Write for new staff."}).json()["id"]
        P = f"/api/personal/projects/{pid}"
        for title, text in [("Leave policy 2025", "Staff get 12 days of leave."), ("Leave policy 2023", "Staff got 10 days.")]:
            s.add(PkSource(project_id=pid, user_id=pat.id, kind="note", title=title, text=text, status="ready", chunks=1))
        s.commit()

        # Studio: from every ready source, with the instructions; saved as a tagged note titled from its heading
        r = c.post(f"{P}/studio", json={"kind": "briefing", "focus": "part-time staff"})
        assert r.status_code == 200, r.text
        note = r.json()
        assert note["kind"] == "note" and note["title"] == "Leave at a glance" and note["tags"] == ["studio", "briefing"]
        assert "12 days" in note["text"] and set(note["from_sources"]) == {"Leave policy 2025", "Leave policy 2023"}
        assert "Write for new staff." in seen["system"] and "part-time staff" in seen["ask"] and "Staff got 10 days." in seen["ask"]
        assert seen["kw"]["kind"] == "personal"
        one = s.scalar(pk.select(PkSource.id).where(PkSource.title == "Leave policy 2025"))
        assert c.post(f"{P}/studio", json={"kind": "compare", "source_ids": [one]}).status_code == 400      # needs two
        assert c.post(f"{P}/studio", json={"kind": "poem"}).status_code == 400

        # a chat to export and share
        ch = PkChat(project_id=pid, user_id=pat.id, title="Leave days")
        s.add(ch)
        s.flush()
        s.add_all([PkMessage(chat_id=ch.id, user_id=pat.id, role="user", content="How many days?"),
                   PkMessage(chat_id=ch.id, user_id=pat.id, role="assistant", content="## Answer\n\n- **12 days** [1]",
                             citations=[{"n": 1, "source_id": one, "title": "Leave policy 2025", "snippet": "Staff get 12 days"}])])
        s.commit()
        md = c.get(f"{P}/chats/{ch.id}/export?format=md")
        assert md.status_code == 200 and "attachment" in md.headers["content-disposition"]
        assert md.text.startswith("# Leave days") and "## You" in md.text and "1. Leave policy 2025" in md.text
        docx = c.get(f"{P}/chats/{ch.id}/export?format=docx")
        texts = [p.text for p in Document(io.BytesIO(docx.content)).paragraphs]
        assert texts[0] == "Leave days" and "12 days [1]" in texts and any(t.startswith("Sources: [1] Leave policy 2025") for t in texts)
        assert c.get(f"{P}/chats/{ch.id}/export?format=pdf").status_code == 400

        # share: a read-only link for anyone signed in; the same link again; off again → 404
        tok = c.post(f"{P}/chats/{ch.id}/share").json()["token"]
        assert c.post(f"{P}/chats/{ch.id}/share").json()["token"] == tok
        assert c.get(f"{P}/chats").json()[0]["share_token"] == tok
        who["u"] = lee                                                         # not in the project
        view = c.get(f"/api/personal/shared/{tok}").json()
        assert view["title"] == "Leave days" and view["by"] == "Pat" and view["mine"] is False and len(view["messages"]) == 2
        assert c.post(f"{P}/chats/{ch.id}/share").status_code == 404           # Lee can't share Pat's chat (or see the project)
        assert c.get("/api/personal/shared/short").status_code == 404
        who["u"] = pat
        c.delete(f"{P}/chats/{ch.id}/share")
        assert c.get(f"/api/personal/shared/{tok}").status_code == 404
    finally:
        app.dependency_overrides.clear()


@needs_db
def test_usage_for_you_and_for_admins(env, monkeypatch) -> None:
    from datetime import timedelta

    from fastapi.testclient import TestClient

    from app.db import get_db
    from app.main import app
    from app.models import PkChat, PkMessage, PkProject, PkSource, User, now
    from app.users import current_user

    s = env[0]
    pat = User(name="Pat", password_hash="x", personal_kb=True)
    ada = User(name="Ada", password_hash="x", is_admin=True, role="admin")
    s.add_all([pat, ada])
    s.flush()
    p = PkProject(name="Handbook", owner_id=pat.id)
    s.add(p)
    s.flush()
    s.add_all([PkSource(project_id=p.id, user_id=pat.id, kind="note", title="A", text="x", size=1000, status="ready"),
               PkSource(project_id=p.id, user_id=pat.id, kind="note", title="Brief", text="y", size=500, status="ready", tags=["studio", "briefing"])])
    c1 = PkChat(project_id=p.id, user_id=pat.id, title="t")
    s.add(c1)
    s.flush()
    s.add_all([PkMessage(chat_id=c1.id, user_id=pat.id, role="user", content="q1"), PkMessage(chat_id=c1.id, user_id=pat.id, role="assistant", content="a"),
               PkMessage(chat_id=c1.id, user_id=pat.id, role="user", content="q2"),
               PkMessage(chat_id=c1.id, user_id=pat.id, role="user", content="old", created_at=now() - timedelta(days=70))])
    s.commit()
    who = {"u": pat}
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: who["u"]
    c = TestClient(app)
    try:
        u = c.get("/api/personal/usage").json()
        assert (u["questions"], u["chats"], u["studio"], u["added"], u["projects"], u["sources"], u["bytes"]) == (2, 1, 1, 2, 1, 2, 1500)
        assert len(u["days"]) == 1 and u["days"][0]["questions"] == 2               # the old question is another month
        assert c.get("/api/personal/usage?month=nope").status_code == 400
        assert c.get("/api/personal/usage/everyone").status_code == 403            # not an admin
        who["u"] = ada
        e = c.get("/api/personal/usage/everyone").json()
        assert [r["name"] for r in e["people"]][0] == "Pat" and e["total"]["questions"] == 2 and e["total"]["bytes"] == 1500
    finally:
        app.dependency_overrides.clear()
