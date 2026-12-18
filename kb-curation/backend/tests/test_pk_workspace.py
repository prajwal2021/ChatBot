"""Personal KB workspace: instructions, starred and renamed chats, Recents across projects, search."""
from __future__ import annotations

from conftest import needs_db


@needs_db
def test_instructions_stars_recents_and_search(env, monkeypatch, tmp_path) -> None:
    from fastapi.testclient import TestClient

    from app import assistant as asst, personal as pk
    from app.db import get_db
    from app.main import app
    from app.models import PkChat, PkChunk, PkMessage, User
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
    c = TestClient(app)
    try:
        a = c.post("/api/personal/projects", json={"name": "Handbook", "description": "HR", "instructions": "  Answer in bullet points.  "}).json()
        b = c.post("/api/personal/projects", json={"name": "Budget 2026"}).json()
        assert a["instructions"] == "Answer in bullet points."
        assert c.patch(f"/api/personal/projects/{b['id']}", json={"instructions": "Use USD."}).json()["instructions"] == "Use USD."
        note = c.post(f"/api/personal/projects/{a['id']}/sources/note", json={"title": "Leave policy", "content": "12 days."}).json()
        s.add(PkChunk(source_id=note["id"], project_id=a["id"], user_id=pat.id, position=0, text="Staff get 12 days of leave a year."))   # as indexing would
        s.commit()

        # the instructions reach the assistant's system prompt
        scope = asst.Scope(project_ids=[a["id"]], source_ids=None, title="Handbook", instructions="Answer in bullet points.")
        assert "<instructions>\nAnswer in bullet points.\n</instructions>" in asst.system_prompt(s, scope)

        chats = []
        for pid, title, said in [(a["id"], "Leave days", "How many leave days do staff get?"), (b["id"], "Travel costs", "What is the travel budget?")]:
            ch = PkChat(project_id=pid, user_id=pat.id, title=title)
            s.add(ch)
            s.flush()
            s.add(PkMessage(chat_id=ch.id, user_id=pat.id, role="user", content=said))
            chats.append(ch)
        lee_chat = PkChat(project_id=b["id"], user_id=lee.id, title="Lee's secret travel chat")
        s.add(lee_chat)
        s.commit()

        # star and rename your own chat; not someone else's
        r = c.patch(f"/api/personal/projects/{a['id']}/chats/{chats[0].id}", json={"starred": True, "title": " Staff leave "})
        assert r.status_code == 200 and r.json()["starred"] is True and r.json()["title"] == "Staff leave"
        assert c.patch(f"/api/personal/projects/{a['id']}/chats/{chats[0].id}", json={"title": " "}).status_code == 400
        assert c.patch(f"/api/personal/projects/{b['id']}/chats/{lee_chat.id}", json={"starred": True}).status_code == 403   # Pat owns the project: may read it, not change it

        # Recents: every project, newest first, with where each lives; Starred: only starred; never other people's
        rec = c.get("/api/personal/chats").json()
        assert {x["title"] for x in rec} == {"Staff leave", "Travel costs"}
        assert all(x["project"]["name"] in ("Handbook", "Budget 2026") for x in rec)
        assert [x["title"] for x in c.get("/api/personal/chats?starred=1").json()] == ["Staff leave"]

        # search: projects, chats by title or what was said (with the matching line), sources by title
        found = c.get("/api/personal/search?q=travel").json()
        assert [x["title"] for x in found["chats"]] == ["Travel costs"] and "travel budget" in found["chats"][0]["snippet"]
        assert pk._snippet("| **Penalty** | 5% [1] |", "penalty") == "Penalty 5%"                    # no table bars or marks
        assert pk._snippet("| --- | :---: |\n| Late window | 72 hours |", "72") == "Late window 72 hours"
        assert pk._snippet("word " * 30 + "target here", "target").startswith("…word ")              # starts on a whole word
        assert c.get("/api/personal/search?q=budget").json()["projects"][0]["name"] == "Budget 2026"
        assert c.get("/api/personal/search?q=leave policy").json()["sources"][0]["title"] == "Leave policy"
        body = c.get("/api/personal/search?q=12 days").json()["sources"]                   # found by what the source says
        assert [x["title"] for x in body] == ["Leave policy"] and "12 days" in body[0]["snippet"]
        assert c.get("/api/personal/search?q=secret").json()["chats"] == []          # Lee's chat stays Lee's
        assert c.get("/api/personal/search?q=").json() == {"projects": [], "chats": [], "sources": []}

        # someone outside the projects finds nothing of them
        who["u"] = lee
        assert c.get("/api/personal/search?q=handbook").json()["projects"] == []
        assert [x["title"] for x in c.get("/api/personal/chats").json()] == []      # Lee is not in Budget 2026
    finally:
        app.dependency_overrides.clear()
