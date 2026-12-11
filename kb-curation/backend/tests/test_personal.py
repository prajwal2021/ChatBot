"""Personal KB: each person's own sources, found by a hybrid search, and private to them."""
from __future__ import annotations

import io
import zipfile

import numpy as np
from conftest import needs_db


def test_split_and_read(tmp_path) -> None:
    from app import personal as pk

    text = "\n\n".join(f"Paragraph {i}. " + "Words that fill the line. " * 12 for i in range(30))
    parts = pk.split(text)
    assert len(parts) > 5 and all(len(p) <= pk.CHUNK for p in parts) and parts[0].startswith("Paragraph 0")
    assert "Paragraph 29" in parts[-1]
    (tmp_path / "a.md").write_text("# Leave\nStaff get 12 days.")
    assert "12 days" in pk.read_file(tmp_path / "a.md", "a.md")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ppt/slides/slide1.xml", '<p:sld xmlns:p="p" xmlns:a="a"><a:t>Budget review</a:t><a:t>Q3 is over plan</a:t></p:sld>')
    (tmp_path / "d.pptx").write_bytes(buf.getvalue())
    assert "Q3 is over plan" in pk.read_file(tmp_path / "d.pptx", "d.pptx")
    try:
        pk.read_file(tmp_path / "a.md", "a.exe")
        raise AssertionError("an unknown type must be refused")
    except pk.PkError:
        pass


def test_answer_names_who_added_each_passage(monkeypatch) -> None:
    from app import ai
    from app import personal as pk

    sent: dict = {}
    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "ask", lambda system, msgs, **kw: sent.setdefault("msgs", msgs) and "ok")
    pk.answer("q", [{"source_id": 1, "title": "Leave policy", "position": 0, "text": "12 days", "by": "Pat", "project": "Handbook"}], [])
    assert "From “Leave policy” (added by Pat, Handbook)" in sent["msgs"][-1]["content"]


@needs_db
def test_projects_and_access(env, monkeypatch, tmp_path) -> None:
    from fastapi.testclient import TestClient

    from app import personal as pk
    from app.db import get_db
    from app.main import app
    from app.models import User
    from app.users import current_user

    s = env[0]
    pat, lee = User(name="Pat", password_hash="x"), User(name="Lee", password_hash="x")
    kim = User(name="Kim", password_hash="x", personal_kb=False)
    sky = User(name="Sky", password_hash="x", pk_can_create=False)
    ada = User(name="Ada", password_hash="x", is_admin=True)
    s.add_all([pat, lee, kim, sky, ada])
    s.commit()
    who = {"u": pat}
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: who["u"]
    monkeypatch.setattr(pk, "DATA_DIR", tmp_path)
    c = TestClient(app)
    try:
        r = c.post("/api/personal/projects", json={"name": "Robot", "members": [{"user_id": lee.id, "can_upload": True}]})
        assert r.status_code == 200, r.text
        p = r.json()
        pid = p["id"]
        assert p["role"] == "owner" and p["members"] == 2 and p["owner"] == {"id": pat.id, "name": "Pat"}
        assert c.post("/api/personal/projects", json={"name": "  "}).status_code == 400
        for bad in ([{"user_id": pat.id}], [{"user_id": lee.id}, {"user_id": lee.id}], [{"user_id": 99999}], [{"user_id": kim.id}]):
            assert c.post("/api/personal/projects", json={"name": "X", "members": bad}).status_code == 400
            assert c.put(f"/api/personal/projects/{pid}/members", json=bad).status_code == 400
        assert [x["name"] for x in c.get("/api/personal/projects").json()["projects"]] == ["Robot"]   # nothing half-made
        assert sorted(x["name"] for x in c.get("/api/personal/people").json()) == ["Ada", "Lee", "Sky"]
        (tmp_path / "personal" / "projects" / str(pid)).mkdir(parents=True)

        who["u"] = kim                                                         # Personal KB off for her
        assert c.get("/api/personal/projects").status_code == 403
        who["u"] = sky                                                         # may use it, not create
        assert c.post("/api/personal/projects", json={"name": "Mine"}).status_code == 403
        assert c.get("/api/personal/projects").json() == {"projects": [], "can_create": False}

        who["u"] = lee
        mine = c.get("/api/personal/projects").json()
        assert mine["can_create"] is True
        assert [(x["name"], x["role"], x["can_upload"], x["can_see_chats"]) for x in mine["projects"]] == [("Robot", "member", True, False)]
        assert mine["projects"][0]["people"] == [{"id": pat.id, "name": "Pat"}, {"id": lee.id, "name": "Lee"}]   # owner first, for the card's faces
        assert [m["name"] for m in c.get(f"/api/personal/projects/{pid}").json()["team"]] == ["Lee"]
        assert c.patch(f"/api/personal/projects/{pid}", json={"name": "Mine"}).status_code == 403
        assert c.delete(f"/api/personal/projects/{pid}").status_code == 403
        assert c.put(f"/api/personal/projects/{pid}/members", json=[]).status_code == 403
        assert c.get(f"/api/personal/projects/{pid}").json()["name"] == "Robot"                    # nothing written

        who["u"] = ada                                                         # an admin, not a member: no such project
        assert c.get(f"/api/personal/projects/{pid}").status_code == 404 and c.get("/api/personal/public").json() == []
        who["u"] = pat
        assert c.patch(f"/api/personal/projects/{pid}", json={"is_public": True}).json()["is_public"] is True
        who["u"] = ada
        seen = c.get(f"/api/personal/projects/{pid}").json()
        assert seen["role"] == "visitor" and seen["team"] == [] and not seen["can_upload"]
        assert [x["name"] for x in c.get("/api/personal/public").json()] == ["Robot"]
        assert "people" not in c.get("/api/personal/public").json()[0]   # a visitor doesn't see the team
        assert c.get("/api/personal/projects").json()["projects"] == []      # a visitor is not in it

        who["u"] = pat
        assert c.put(f"/api/personal/projects/{pid}/members", json=[]).status_code == 200
        assert c.patch(f"/api/personal/projects/{pid}", json={"is_public": False}).status_code == 200
        who["u"] = lee                                                         # removed: gone at once
        assert c.get(f"/api/personal/projects/{pid}").status_code == 404

        who["u"] = pat
        assert c.delete(f"/api/personal/projects/{pid}").json() == {"ok": True}
        assert c.get("/api/personal/projects").json()["projects"] == []
        assert not (tmp_path / "personal" / "projects" / str(pid)).exists()
    finally:
        app.dependency_overrides.clear()


@needs_db
def test_project_sources_and_chats(env, monkeypatch, tmp_path) -> None:
    from fastapi.testclient import TestClient

    from app import personal as pk
    from app.db import get_db
    from app.main import app
    from app.models import User
    from app.users import current_user

    s = env[0]
    pat, lee, ada = User(name="Pat", password_hash="x"), User(name="Lee", password_hash="x"), User(name="Ada", password_hash="x", is_admin=True)
    s.add_all([pat, lee, ada])
    s.commit()
    who = {"u": pat}
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: who["u"]

    class Same:                                                              # index on the test session, at once, and leave it open
        def __getattr__(self, name):
            return (lambda: None) if name == "close" else getattr(s, name)
    monkeypatch.setattr(pk, "SessionLocal", Same)
    monkeypatch.setattr(pk, "start", pk.process)
    monkeypatch.setattr(pk, "DATA_DIR", tmp_path)

    def vec(text: str) -> np.ndarray:                                        # a stand-in embedding: one axis per topic
        t = text.lower()
        return np.asarray([("vacation" in t or "leave" in t or "time off" in t) + 0.01, ("parking" in t or "garage" in t) + 0.01, 0.01], dtype=np.float32)
    monkeypatch.setattr(pk, "OPENAI_API_KEY", "test")
    monkeypatch.setattr(pk, "embed", lambda texts: [vec(t) for t in texts])
    asked: dict = {}

    def fake_answer(question, passages, history):
        asked.update(passages=passages, history=history)
        return f"Staff get 12 days [1]. Not this one [{len(passages) + 3}]." if passages else "Nothing found."
    monkeypatch.setattr(pk, "answer", fake_answer)
    c = TestClient(app)

    def lee_can(upload: bool, see: bool) -> None:
        who["u"] = pat
        assert c.put(f"/api/personal/projects/{pid}/members", json=[{"user_id": lee.id, "can_upload": upload, "can_see_chats": see}]).status_code == 200
        who["u"] = lee
    try:
        pid = c.post("/api/personal/projects", json={"name": "Handbook", "members": [{"user_id": lee.id}]}).json()["id"]
        other = c.post("/api/personal/projects", json={"name": "Other"}).json()["id"]
        P, O = f"/api/personal/projects/{pid}", f"/api/personal/projects/{other}"
        elsewhere = c.post(f"{O}/sources/note", json={"title": "Elsewhere", "content": "Vacation is 99 days in the other project."}).json()["id"]

        up = c.post(f"{P}/sources/upload", params={"filename": "Leave policy.md"}, content=b"# Leave\nStaff get 12 days of vacation each year.")
        assert up.status_code == 200 and up.json()["title"] == "Leave policy" and up.json()["added_by"] == "Pat" and up.json()["mine"] is True
        leave = up.json()["id"]
        assert (tmp_path / "personal" / "projects" / str(pid) / f"{leave}.md").exists()
        note = c.post(f"{P}/sources/note", json={"title": "Parking", "content": "The garage on 4th street opens at 6 am."}).json()
        assert c.post(f"{P}/sources/upload", params={"filename": "virus.exe"}, content=b"x").status_code == 400
        rows = c.get(f"{P}/sources").json()["sources"]
        assert {r["title"] for r in rows} == {"Leave policy", "Parking"} and all(r["status"] == "ready" and r["embedded"] for r in rows)
        assert c.get(f"{P}/sources/{elsewhere}").status_code == 404                        # another project's source, even my own

        r = c.post(f"{P}/ask", json={"question": "How much time off do staff get?"}).json()   # no shared words: found by meaning
        assert asked["passages"][0]["source_id"] == leave and all(x["source_id"] != elsewhere for x in asked["passages"])
        assert [x["n"] for x in r["message"]["citations"]] == [1] and r["message"]["citations"][0]["title"] == "Leave policy"
        assert asked["passages"][0]["by"] == "Pat" and asked["passages"][0]["project"] == "Handbook"     # who added it, and where
        assert r["message"]["citations"][0]["by"] == "Pat" and r["message"]["citations"][0]["project"] == "Handbook"
        pat_chat = r["chat"]["id"]
        c.post(f"{P}/ask", json={"question": "When does the garage open?", "source_ids": [leave], "chat_id": pat_chat})
        assert all(x["source_id"] == leave for x in asked["passages"]) and len(asked["history"]) == 2    # only the chosen source, with the chat so far
        assert len(c.get(f"{P}/chats/{pat_chat}").json()["messages"]) == 4
        edited = c.put(f"{P}/sources/{note['id']}", json={"content": "The garage is closed for repairs."}).json()
        assert edited["status"] == "ready" and "closed for repairs" in edited["text"]
        assert c.put(f"{P}/sources/{leave}", json={"content": "x"}).status_code == 400          # a file is not edited here
        assert c.get(f"{P}/sources/{leave}/file").content.startswith(b"# Leave")

        who["u"] = lee                                                         # a member who may only ask
        assert c.post(f"{P}/sources/upload", params={"filename": "b.md"}, content=b"Bikes go in the rack.").status_code == 403
        assert c.post(f"{P}/sources/note", json={"title": "x", "content": "y"}).status_code == 403
        r = c.post(f"{P}/ask", json={"question": "How much time off do staff get?"}).json()
        assert r["message"]["citations"][0]["source_id"] == leave
        lee_chat = r["chat"]["id"]
        assert c.delete(f"{P}/sources/{leave}").status_code == 403
        assert c.get(f"{P}/chats", params={"team": 1}).status_code == 403
        assert c.get(f"{P}/chats/{pat_chat}").status_code == 404
        assert c.post(f"{P}/ask", json={"question": "vacation?", "source_ids": [elsewhere]}).status_code == 400

        lee_can(upload=True, see=False)
        b = c.post(f"{P}/sources/upload", params={"filename": "b.md"}, content=b"Bikes go in the rack.").json()
        assert b["added_by"] == "Lee" and b["mine"] is True
        assert c.put(f"{P}/sources/{leave}", json={"title": "Mine now"}).status_code == 403
        assert c.post(f"{P}/sources/{leave}/reindex").status_code == 403
        assert c.delete(f"{P}/sources/{leave}").status_code == 403
        assert c.delete(f"{P}/sources/{b['id']}").json() == {"ok": True}
        b2 = c.post(f"{P}/sources/upload", params={"filename": "b2.md"}, content=b"More bikes.").json()
        theirs = {x["id"]: x for x in c.get(f"{P}/sources").json()["sources"]}
        assert theirs[leave]["mine"] is False and theirs[leave]["added_by"] == "Pat"

        lee_can(upload=True, see=True)
        team = c.get(f"{P}/chats", params={"team": 1}).json()
        assert {(x["id"], x["by"], x["mine"]) for x in team} == {(pat_chat, "Pat", False), (lee_chat, "Lee", True)}
        assert [x["id"] for x in c.get(f"{P}/chats").json()] == [lee_chat]                    # without team: my own
        seen = c.get(f"{P}/chats/{pat_chat}").json()
        assert seen["mine"] is False and seen["by"] == "Pat" and len(seen["messages"]) == 4
        assert c.post(f"{P}/ask", json={"question": "and parking?", "chat_id": pat_chat}).status_code == 404   # read-only
        assert c.delete(f"{P}/chats/{pat_chat}").status_code == 403

        who["u"] = pat
        assert c.delete(f"{P}/sources/{b2['id']}").json() == {"ok": True}                    # the owner deletes anyone's
        assert c.put(f"{P}/members", json=[]).status_code == 200                              # Lee removed
        assert c.get(f"{P}/chats/{lee_chat}").json()["by"] == "Lee"                          # their chat stays readable
        who["u"] = lee
        assert c.get(f"{P}/sources").status_code == 404

        who["u"] = pat
        c.patch(P, json={"is_public": True})
        who["u"] = ada                                                         # a visitor: read and ask, nothing else
        assert {x["title"] for x in c.get(f"{P}/sources").json()["sources"]} == {"Leave policy", "Parking"}
        ada_chat = c.post(f"{P}/ask", json={"question": "How many vacation days?"}).json()["chat"]["id"]
        assert [x["id"] for x in c.get(f"{P}/chats").json()] == [ada_chat]
        assert c.post(f"{P}/sources/upload", params={"filename": "c.md"}, content=b"x").status_code == 403
        assert c.get(f"{P}/chats", params={"team": 1}).status_code == 403
        assert c.get(f"{P}/chats/{pat_chat}").status_code == 404
        who["u"] = pat                                                         # a visitor's chat is private to them
        assert ada_chat not in {x["id"] for x in c.get(f"{P}/chats", params={"team": 1}).json()}
        assert c.get(f"{P}/chats/{ada_chat}").status_code == 404
        c.patch(P, json={"is_public": False})
        who["u"] = ada
        assert c.get(f"{P}/chats/{ada_chat}").status_code == 404
        asked.clear()
        assert c.post(f"{P}/ask", json={"question": "How many vacation days?"}).status_code == 404
        assert asked == {}                                                     # nothing of the team's reaches her answer

        who["u"] = pat
        monkeypatch.setattr(pk, "MAX_SOURCES", 2)                              # counted per project: Other's note doesn't count here
        assert c.post(f"{P}/sources/upload", params={"filename": "c.md"}, content=b"x").status_code == 400
        assert c.delete(f"{P}/sources/{leave}").json() == {"ok": True}
        assert not (tmp_path / "personal" / "projects" / str(pid) / f"{leave}.md").exists()
        assert [x["title"] for x in c.get(f"{P}/sources").json()["sources"]] == ["Parking"]
        assert c.post(f"{P}/sources/upload", params={"filename": "c.md"}, content=b"x").status_code == 200

        who["u"] = ada                                                         # deleting Pat's account takes her projects and their files
        assert c.delete(f"/api/admin/users/{pat.id}").status_code == 200
        assert not (tmp_path / "personal" / "projects" / str(pid)).exists()
    finally:
        app.dependency_overrides.clear()


def _client(env, monkeypatch, tmp_path, users):
    """The app on the test session, signed in as who["u"], with uploads kept under tmp_path and not indexed."""
    from fastapi.testclient import TestClient

    from app import personal as pk
    from app.db import get_db
    from app.main import app
    from app.users import current_user

    s = env[0]
    s.add_all(users)
    s.commit()
    who = {"u": users[0]}
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: who["u"]
    monkeypatch.setattr(pk, "DATA_DIR", tmp_path)
    monkeypatch.setattr(pk, "start", lambda sid: None)
    return TestClient(app), who, s


@needs_db
def test_deleting_a_member_keeps_the_files_they_added(env, monkeypatch, tmp_path) -> None:
    from app.main import app
    from app.models import User

    pat, lee, ada = User(name="Pat", password_hash="x"), User(name="Lee", password_hash="x"), User(name="Ada", password_hash="x", is_admin=True)
    c, who, _ = _client(env, monkeypatch, tmp_path, [pat, lee, ada])
    try:
        pid = c.post("/api/personal/projects", json={"name": "Robot", "members": [{"user_id": lee.id, "can_upload": True}]}).json()["id"]
        who["u"] = lee
        sid = c.post(f"/api/personal/projects/{pid}/sources/upload", params={"filename": "spec.md"}, content=b"Arm spec").json()["id"]
        who["u"] = ada
        assert c.delete(f"/api/admin/users/{lee.id}").status_code == 200       # Lee leaves the team's account list
        who["u"] = pat
        rows = c.get(f"/api/personal/projects/{pid}/sources").json()["sources"]
        assert [(r["id"], r["added_by"]) for r in rows] == [(sid, "Pat")]         # the team keeps the file; the owner holds it now
        assert (tmp_path / "personal" / "projects" / str(pid) / f"{sid}.md").exists()
    finally:
        app.dependency_overrides.clear()


@needs_db
def test_owner_can_still_save_the_team_after_a_member_loses_personal_kb(env, monkeypatch, tmp_path) -> None:
    from app.main import app
    from app.models import User

    pat, lee, sky, kim = (User(name=n, password_hash="x") for n in ("Pat", "Lee", "Sky", "Kim"))
    c, who, s = _client(env, monkeypatch, tmp_path, [pat, lee, sky, kim])
    try:
        pid = c.post("/api/personal/projects", json={"name": "Robot", "members": [{"user_id": lee.id}, {"user_id": sky.id}]}).json()["id"]
        lee.personal_kb = kim.personal_kb = False                               # an admin turns it off for Lee (and Kim)
        s.commit()
        r = c.put(f"/api/personal/projects/{pid}/members", json=[{"user_id": lee.id}, {"user_id": sky.id, "can_upload": True}])
        assert r.status_code == 200, r.text                                     # changing Sky doesn't trip over Lee
        assert [(m["name"], m["can_upload"]) for m in r.json()["team"]] == [("Lee", False), ("Sky", True)]
        assert c.put(f"/api/personal/projects/{pid}/members", json=[{"user_id": lee.id}, {"user_id": kim.id}]).status_code == 400   # still no adding Kim
    finally:
        app.dependency_overrides.clear()
