"""Team KB: dev team members ask about each other's Personal KB projects, private ones included."""
from __future__ import annotations

import numpy as np
from conftest import needs_db


@needs_db
def test_team_kb(env, monkeypatch, tmp_path) -> None:
    from fastapi.testclient import TestClient

    from app import personal as pk
    from app.db import get_db
    from app.main import app
    from app.models import User
    from app.users import current_user

    s = env[0]
    pat, lee = User(name="Pat", password_hash="x", team_role="member"), User(name="Lee", password_hash="x", team_role="manager")
    kim, ada = User(name="Kim", password_hash="x"), User(name="Ada", password_hash="x", is_admin=True)
    s.add_all([pat, lee, kim, ada])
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
    monkeypatch.setattr(pk, "OPENAI_API_KEY", "test")
    monkeypatch.setattr(pk, "embed", lambda texts: [np.asarray([0.01, 0.01, 0.01], dtype=np.float32) for _ in texts])
    asked: dict = {}

    def fake_answer(question, passages, history):
        asked.update(passages=passages, history=history)
        return "Here it is [1]." if passages else "Nothing found."
    monkeypatch.setattr(pk, "answer", fake_answer)
    c = TestClient(app)

    def project(owner: User, name: str, note: str, members: list[int] = ()) -> int:
        who["u"] = owner
        pid = c.post("/api/personal/projects", json={"name": name, "members": [{"user_id": m} for m in members]}).json()["id"]
        assert c.post(f"/api/personal/projects/{pid}/sources/note", json={"title": name, "content": note}).status_code == 200
        return pid
    try:
        robot = project(pat, "Robot", "Robot arm torque limits.")
        project(lee, "Budget", "Budget for robot parts.", [pat.id])          # Pat is a member: it counts as Pat's work
        secret = project(kim, "Secret", "Robot secret plans.")                # Kim is not on the dev team
        shared = project(kim, "Shared", "Kim and Pat's notes.", [pat.id])     # Kim's own project, but Pat is in it

        assert c.get(f"/api/personal/projects/{secret}").json()["team_can_ask"] is False   # told who can search it
        assert c.get(f"/api/personal/projects/{shared}").json()["team_can_ask"] is True
        assert all(x["team_can_ask"] is (x["name"] == "Shared") for x in c.get("/api/personal/projects").json()["projects"])
        T = "/api/personal/team"

        for u in (kim, ada):                                                  # no role, admins included: no Team KB
            who["u"] = u
            assert c.get(f"{T}/people").status_code == 403
            assert c.post(f"{T}/ask", json={"about": "everyone", "question": "robot"}).status_code == 403
        who["u"] = pat
        assert [(p["name"], p["team_role"]) for p in c.get(f"{T}/people").json()] == [("Lee", "manager"), ("Pat", "member")]
        assert c.get(f"{T}/scope", params={"about": f"user:{pat.id}"}).json() == {"projects": 3, "files": 3}

        r = c.post(f"{T}/ask", json={"about": f"user:{pat.id}", "question": "robot"})
        assert r.status_code == 200, r.text
        r = r.json()
        assert {p["project"] for p in asked["passages"]} <= {"Robot", "Budget", "Shared"} and "Robot" in {p["project"] for p in asked["passages"]}   # owned + member, never Secret
        assert r["message"]["citations"][0]["by"] in {"Pat", "Lee"}
        c.post(f"{T}/ask", json={"about": "manager", "question": "robot"})
        assert {p["project"] for p in asked["passages"]} == {"Budget"}
        c.post(f"{T}/ask", json={"about": "everyone", "question": "robot"})
        assert "Secret" not in {p["project"] for p in asked["passages"]}

        for bad in (f"user:{kim.id}", "user:999999", "user:abc", "user:99999999999", "user:²", f"user:00000000000000000{pat.id}"):   # not on the team, unknown, malformed: all alike
            assert c.post(f"{T}/ask", json={"about": bad, "question": "robot"}).status_code == 404
            assert c.get(f"{T}/scope", params={"about": bad}).status_code == 404
        assert c.post(f"{T}/ask", json={"about": "boss", "question": "robot"}).status_code == 400
        assert c.post(f"{T}/ask", json={"about": "everyone", "question": "  "}).status_code == 400
        assert len(c.get(f"{T}/chats").json()) == 3                           # refused questions save nothing

        cid = r["chat"]["id"]
        assert c.post(f"{T}/ask", json={"about": f"user:{pat.id}", "question": "and arms?", "chat_id": cid}).status_code == 200
        assert len(asked["history"]) == 2 and len(c.get(f"{T}/chats/{cid}").json()["messages"]) == 4
        assert c.post(f"{T}/ask", json={"about": "everyone", "question": "x", "chat_id": cid}).status_code == 400
        labels = {x["id"]: x["label"] for x in c.get(f"{T}/chats").json()}
        assert labels[cid] == "Pat" and sorted(labels.values()) == ["Everyone", "Managers", "Pat"]
        assert all(x["id"] != cid for x in c.get(f"/api/personal/projects/{robot}/chats").json())   # not a project chat

        who["u"] = lee                                                        # someone else's team chat: as if it did not exist
        assert c.get(f"{T}/chats/{cid}").status_code == 404
        assert c.delete(f"{T}/chats/{cid}").status_code == 404
        assert c.post(f"{T}/ask", json={"about": f"user:{pat.id}", "question": "x", "chat_id": cid}).status_code == 404

        who["u"] = pat
        lee_chat = c.post(f"{T}/ask", json={"about": f"user:{lee.id}", "question": "budget"}).json()["chat"]["id"]
        s.get(User, lee.id).team_role = None                                  # Lee leaves the dev team
        s.commit()
        assert c.get(f"{T}/chats/{lee_chat}").status_code == 200              # the old chat still opens
        assert c.post(f"{T}/ask", json={"about": f"user:{lee.id}", "question": "x", "chat_id": lee_chat}).status_code == 404
        assert c.post(f"{T}/ask", json={"about": "manager", "question": "x"}).status_code == 400   # no managers left
        assert c.get(f"{T}/scope", params={"about": "everyone"}).json()["projects"] == 3           # Budget stays: Pat is a member

        assert c.delete(f"{T}/chats/{cid}").json() == {"ok": True}
        assert c.get(f"{T}/chats/{cid}").status_code == 404

        del app.dependency_overrides[current_user]                            # no session cookie: not signed in
        assert c.get(f"{T}/people").status_code == 401 and c.post(f"{T}/ask", json={"about": "everyone", "question": "x"}).status_code == 401
    finally:
        app.dependency_overrides.clear()
