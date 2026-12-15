"""Voice: the version the chatbot reads, sent to an ElevenLabs agent in place of the one sent before."""
from __future__ import annotations

import pytest

from tests.conftest import needs_db

pytestmark = needs_db


@pytest.fixture()
def vc(env, monkeypatch):
    from fastapi.testclient import TestClient

    from app import voice
    from app.db import get_db
    from app.main import app
    from app.models import CbEntry, CbSource, User
    from app.users import current_user

    s, bot, sn = env
    admin = User(name="Admin", password_hash="x", is_admin=True)
    sam = User(name="Sam", password_hash="x", kb_ids=[bot.id])
    s.add_all([admin, sam, CbSource(chatbot_id=bot.id, feed_on=True),
               CbEntry(chatbot_id=bot.id, title="Refunds", content="Refunds end after 30 days.", status="live", position=0)])
    s.commit()
    from app import chatbot_kb
    chatbot_kb.publish_version(s, bot, "First", "Pat")
    eleven = {"docs": {}, "agent": {"name": "Ava K-12", "kb": [{"type": "file", "name": "Hours.pdf", "id": "other", "usage_mode": "prompt"}]},
              "calls": [], "fail_patch": False}

    def call(method, path, **kw):
        eleven["calls"].append((method, path))
        if path.endswith("/knowledge-base/text"):
            eleven["n"] = eleven.get("n", 0) + 1
            did = f"doc{eleven['n']}"
            eleven["docs"][did] = kw["json"]
            return {"id": did, "name": kw["json"]["name"]}
        if method == "GET" and path.endswith("/agents"):
            return {"agents": [{"agent_id": "ag1", "name": "Ava K-12"}]}
        if method == "GET":
            if not path.endswith("/ag1"):
                raise voice.VoiceError("ElevenLabs doesn't know that agent or document.")
            return {"name": eleven["agent"]["name"], "conversation_config": {"agent": {"prompt": {"knowledge_base": list(eleven["agent"]["kb"])}}}}
        if method == "PATCH":
            if eleven["fail_patch"]:
                raise voice.VoiceError("ElevenLabs answered with an error (500): boom")
            eleven["agent"]["kb"] = kw["json"]["conversation_config"]["agent"]["prompt"]["knowledge_base"]
            return {}
        if method == "DELETE":
            eleven["docs"].pop(path.rsplit("/", 1)[1], None)
            return {}
        raise AssertionError(path)

    monkeypatch.setattr(voice, "_call", call)
    monkeypatch.setattr(voice, "ELEVENLABS_API_KEY", "k")
    who = {"user": admin}
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: who["user"]
    yield TestClient(app), s, bot, voice, eleven, who, sam, chatbot_kb
    app.dependency_overrides.clear()


def test_link_send_and_replace(vc):
    from app.models import CbEntry

    c, s, bot, voice, eleven, who, sam, chatbot_kb = vc
    st = c.get("/api/chatbots/k12/voice").json()
    assert st["available"] and st["link"] is None and st["published_version"] == 1 and st["entries"] == 1
    assert c.post("/api/chatbots/k12/voice/send").status_code == 400                       # no agent chosen
    assert c.get("/api/chatbots/k12/voice/agents").json() == [{"agent_id": "ag1", "name": "Ava K-12"}]
    assert c.put("/api/chatbots/k12/voice", json={"agent_id": "nope"}).status_code == 502   # checked with ElevenLabs
    assert c.put("/api/chatbots/k12/voice", json={"agent_id": "ag1"}).json()["link"]["behind"] is True

    st = c.post("/api/chatbots/k12/voice/send").json()
    assert st["link"]["version"] == 1 and st["link"]["behind"] is False and st["link"]["pushed_by"] == "Admin"
    assert eleven["docs"]["doc1"]["text"] == "If asked questions about Refunds, answer with\nRefunds end after 30 days."
    assert [d["id"] for d in eleven["agent"]["kb"]] == ["other", "doc1"] and eleven["agent"]["kb"][1]["usage_mode"] == "auto"   # theirs stays

    # a new version takes the old document's place, keeps how the agent used it, and the old copy is deleted
    eleven["agent"]["kb"][1]["usage_mode"] = "prompt"
    s.add(CbEntry(chatbot_id=bot.id, title="SAT", content="The SAT is on March 8.", status="live", position=1))
    s.commit()
    chatbot_kb.publish_version(s, bot, "Second", "Pat")
    assert c.get("/api/chatbots/k12/voice").json()["link"]["behind"] is True
    c.put("/api/chatbots/k12/voice", json={"agent_id": "ag1", "auto": True})
    assert voice.auto(s) == 1 and voice.auto(s) == 0
    assert [d["id"] for d in eleven["agent"]["kb"]] == ["other", "doc2"] and eleven["agent"]["kb"][1]["usage_mode"] == "prompt"
    assert list(eleven["docs"]) == ["doc2"] and "The SAT is on March 8." in eleven["docs"]["doc2"]["text"]

    # the agent could not be changed: the new document is taken away again and the link says why
    eleven["fail_patch"] = True
    r = c.post("/api/chatbots/k12/voice/send")
    assert r.status_code == 502 and list(eleven["docs"]) == ["doc2"]
    s.expire_all()
    assert "500" in c.get("/api/chatbots/k12/voice").json()["link"]["error"]

    who["user"] = sam                                                                      # admins only
    assert c.get("/api/chatbots/k12/voice").status_code == 403
