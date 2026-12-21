"""Personal KB in Claude: the connector's pk_ tools, for people with Personal KB (KB owners too, who have no Orbit)."""
from __future__ import annotations

from conftest import needs_db


@needs_db
def test_continue_a_personal_kb_chat_in_claude(env, monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from sqlalchemy.orm import sessionmaker

    from app import activity_log as al, orbit_connect as oc
    from app.db import get_db
    from app.main import app
    from app.models import PkChat, PkChunk, PkMessage, PkProject, PkSource, User

    s = env[0]
    monkeypatch.setattr(al, "SessionLocal", sessionmaker(s.get_bind(), expire_on_commit=False))
    ryan = User(name="Ryan", password_hash="x", role="kb_owner", personal_kb=True, kb_ids=[])   # Personal KB, no Orbit
    lee = User(name="Lee", password_hash="x", personal_kb=True)
    s.add_all([ryan, lee])
    s.flush()
    p = PkProject(name="Handbook", owner_id=ryan.id, instructions="Answer in bullet points.")
    other = PkProject(name="Lee's notes", owner_id=lee.id)
    s.add_all([p, other])
    s.flush()
    src = PkSource(project_id=p.id, user_id=ryan.id, kind="note", title="Leave policy", status="ready", chunks=1)
    s.add(src)
    s.flush()
    s.add(PkChunk(source_id=src.id, project_id=p.id, user_id=ryan.id, position=0, text="Staff get 12 days of leave each year."))
    chat = PkChat(project_id=p.id, user_id=ryan.id, title="Leave days")
    lee_chat = PkChat(project_id=other.id, user_id=lee.id, title="Lee private")
    s.add_all([chat, lee_chat])
    s.flush()
    s.add_all([PkMessage(chat_id=chat.id, user_id=ryan.id, role="user", content="How many leave days?"),
               PkMessage(chat_id=chat.id, user_id=ryan.id, role="assistant", content="12 days [1].",
                         citations=[{"n": 1, "source_id": src.id, "title": "Leave policy", "snippet": "Staff get 12 days"}])])
    raw, _ = oc.issue(s, ryan, "personal", "test")
    s.commit()
    app.dependency_overrides[get_db] = lambda: s
    c = TestClient(app)
    h = {"Authorization": f"Bearer {raw}"}
    rpc = lambda method, params=None, i=1: c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}).json()
    call = lambda name, args: rpc("tools/call", {"name": name, "arguments": args})["result"]
    try:
        init = rpc("initialize", {"protocolVersion": "2025-06-18"})["result"]
        assert "pk_open_chat" in init["instructions"] and "orbit_my_work" not in init["instructions"]
        names = [t["name"] for t in rpc("tools/list")["result"]["tools"]]
        assert names and all(n.startswith(("pk_", "atlas_")) for n in names)              # a KB owner: Personal KB and its Atlas, no Orbit
        assert "error" in rpc("tools/call", {"name": "orbit_my_work", "arguments": {}})        # and Orbit's tools refuse

        assert "Handbook (id" in call("pk_projects", {})["content"][0]["text"]
        assert f"“Leave days” (chat {chat.id})" in call("pk_chats", {"query": "leave"})["content"][0]["text"]
        opened = call("pk_open_chat", {"chat": str(chat.id)})["content"][0]["text"]
        assert "Answer in bullet points." in opened and "How many leave days?" in opened and "[1] “Leave policy”" in opened and f"[source {src.id}]" in opened
        assert "12 days of leave" in call("pk_search", {"query": "leave days", "chat": str(chat.id)})["content"][0]["text"]
        assert "Staff get 12 days" in call("pk_read_source", {"source": str(src.id)})["content"][0]["text"]

        # the continuation goes back into the chat, marked as from Claude
        r = call("pk_save_to_chat", {"chat": "Leave days", "turns": [{"question": "And part-time staff?", "answer": "Pro rata, per the policy."}]})
        assert r["isError"] is False and "Saved 1 turn" in r["content"][0]["text"]
        last = s.scalars(select(PkMessage).where(PkMessage.chat_id == chat.id).order_by(PkMessage.id.desc())).first()
        assert last.content == "Pro rata, per the policy." and last.meta == {"via": "Claude Code"}
        new = call("pk_save_to_chat", {"project": "Handbook", "title": "From Claude", "turns": [{"question": "q", "answer": "a"}]})
        assert "From Claude" in new["content"][0]["text"]

        # nothing of anyone else's
        for name, args in [("pk_open_chat", {"chat": str(lee_chat.id)}), ("pk_search", {"query": "x", "project": str(other.id)}),
                           ("pk_save_to_chat", {"chat": str(lee_chat.id), "turns": [{"question": "q", "answer": "a"}]})]:
            assert call(name, args)["isError"] is True, name
        assert "Lee private" not in call("pk_chats", {})["content"][0]["text"]

        # each tool call is in the activity log, with its arguments and answer
        rows = s.scalars(select(al.ActivityLog).where(al.ActivityLog.kind == "connector")).all()
        assert len(rows) >= 9 and any(r.path == "pk_open_chat" and r.chat_id == chat.id for r in rows)
        saved = next(r for r in rows if r.path == "pk_save_to_chat")
        assert saved.detail["arguments"]["turns"][0]["answer"] == "Pro rata, per the policy." and "Saved 1 turn" in saved.detail["result"]
    finally:
        app.dependency_overrides.clear()
