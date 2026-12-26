"""Atlas: conversations from Claude kept whole, read for memory, filed into projects and linked."""
from __future__ import annotations

import json

from conftest import needs_db

A = ("Person: We need to pick a database for the billing export service.\n\n"
     "Claude: The options are Postgres and DynamoDB. Postgres fits because the reports need joins.\n\n"
     "Person: Agreed, we will use Postgres 16 for the billing export service. Still need to write the nightly export job.\n\n"
     "Claude: Noted. I drafted the schema with an invoices table and a line_items table.")
B = ("Person: Picking up the billing export. The nightly export job is written and deployed now.\n\n"
     "Claude: Good. The job runs at 02:00 and writes CSV files to the reports bucket.\n\n"
     "Person: One open thing: should refunds be a separate file?")


def fake_ai(monkeypatch, seen: list):
    """An AI that answers each of Atlas's three questions from the text it was given."""
    from app import ai, atlas

    def ask_json(system, user, **kw):
        seen.append((system, user))
        if system is atlas.READ_SYSTEM:
            if "nightly export job is written" in user.split("This part:")[1]:
                task = int(user.split("[task, open]")[0].rsplit("id ", 1)[1].strip())      # the open task it was shown
                return {"title": "Billing export job shipped", "summary": "The nightly export job was written and deployed.", "state": "active",
                        "topics": ["billing export", "CSV"],
                        "items": [{"kind": "milestone", "text": "The nightly export job is deployed.", "quote": "The nightly export job is written and deployed now."},
                                  {"kind": "question", "text": "Should refunds be a separate file?", "quote": "should refunds be a separate file?"},
                                  {"kind": "highlight", "text": "Made up.", "quote": "these words are nowhere in the conversation at all"}],
                        "updates": [{"id": task, "status": "done", "note": "Deployed in the next conversation."}, {"id": 999999, "status": "done"}]}
            return {"title": "Billing export database choice", "summary": "Chose Postgres 16 for the billing export service.", "state": "active",
                    "topics": ["billing export", "Postgres"],
                    "items": [{"kind": "decision", "text": "Use Postgres 16 for the billing export service.", "detail": "Reports need joins.",
                               "quote": "we will use   Postgres 16 for the billing export service"},
                              {"kind": "task", "text": "Write the nightly export job.", "quote": "Still need to write the nightly export job."}],
                    "updates": []}
        if system is atlas.PLACE_SYSTEM:
            ids = [int(x.split(":")[0]) for x in user.split("Their projects:")[1].split("Candidate conversations:")[0].split("- id ")[1:]]
            cands = [int(x.split(" ")[0]) for x in user.split("Candidate conversations:")[1].split("id ")[1:]]
            return {"project": ids[0] if ids else None, "new_project": None if ids else {"name": "Billing export", "summary": "The billing export service."},
                    "links": [{"thread": c, "kind": "continues", "why": "Picks up the nightly export job."} for c in cands] + [{"thread": 424242, "kind": "related", "why": "x"}]}
        if system is atlas.SETTLE_SYSTEM:
            return {"updates": []}
        if system is atlas.BRIEF_SYSTEM:
            return {"summary": "Billing export on Postgres 16.", "left_off": "Refunds file is undecided.", "next_steps": ["Decide on refunds"], "status": "active"}
        raise AssertionError("unexpected prompt")

    monkeypatch.setattr(ai, "enabled", lambda: True)
    monkeypatch.setattr(ai, "ask_json", ask_json)
    monkeypatch.setattr(ai, "ask", lambda system, msgs, **kw: "Postgres 16 was chosen [1].")
    monkeypatch.setattr(atlas.pk, "embed", lambda texts: None)
    monkeypatch.setattr(atlas, "queue_thread", lambda tid: None)
    monkeypatch.setattr(atlas, "queue_brief", lambda pid: None)


def test_a_conversation_only_grows() -> None:
    from app.atlas import merge
    old = "Person: one\n\nClaude: two\n\nPerson: three " + "x" * 300
    assert merge("", old) == old
    assert merge(old, old + "\n\nClaude: four") == old + "\n\nClaude: four"            # sent whole again
    assert merge(old, old[20:] + "\n\nClaude: four") == old + "\n\nClaude: four"        # a long session sends only its end
    assert merge(old, old[10:60]) == old                                               # nothing new
    assert merge(old, "Person: something else") == old + "\n\nPerson: something else"  # only what was said since


def test_a_quote_is_found_where_it_was_said() -> None:
    from app.atlas import locate
    part = "Person: Agreed,\n  we’ll use   Postgres 16.\n\nClaude: “Noted” — drafting the schema now, with two tables."
    assert part[locate(part, "we'll use Postgres 16."):].startswith("we’ll use")
    assert part[locate(part, 'Noted" - drafting the schema now'):].startswith("Noted” — drafting")
    assert locate(part, "we will use MySQL 8 for everything") is None
    assert locate(part, "Postgres") is None                                           # too short to prove anything


@needs_db
def test_threads_are_read_filed_linked_and_recalled(env, monkeypatch) -> None:
    from sqlalchemy import select

    from app import atlas, atlas_tools, work_core as core
    from app.atlas_models import AtlasChunk, AtlasItem, AtlasLink, AtlasProject, AtlasThread
    from app.models import User

    s = env[0]
    seen: list = []
    fake_ai(monkeypatch, seen)
    u = User(name="Ryan", password_hash="x", personal_kb=True)
    s.add(u)
    s.flush()
    ctx = core.Ctx(u, origin="connector", via="Claude")
    turns = lambda text: [{"role": "user" if x.startswith("Person: ") else "assistant", "text": x.split(": ", 1)[1]} for x in text.split("\n\n")]

    said = atlas_tools.t_save(s, ctx, {"title": "Billing DB", "turns": turns(A)})
    t1 = s.scalar(select(AtlasThread))
    assert f"thread {t1.id}" in said and t1.text == A and t1.messages == 4
    atlas.read_thread(t1.id, s)
    assert t1.status == "ready" and t1.read_upto == len(A) and t1.title == "Billing DB"       # Claude's title is kept
    p = s.scalar(select(AtlasProject))
    assert p.name == "Billing export" and t1.project_id == p.id and p.left_off == "Refunds file is undecided."
    items = {i.kind: i for i in s.scalars(select(AtlasItem))}
    assert items["decision"].verified and A[items["decision"].at:].startswith("we will use Postgres 16")   # points at the words
    assert items["task"].status == "open"
    assert s.scalars(select(AtlasChunk)).all()

    # the same conversation saved again adds nothing; what was said since is added to the end
    assert "Nothing new" in atlas_tools.t_save(s, ctx, {"thread": str(t1.id), "turns": turns(A)})
    more = "Person: Also add an index on invoice_date, it is the column every report filters on."
    atlas_tools.t_save(s, ctx, {"turns": turns(A + "\n\n" + more)})                             # no thread number: found by its words
    assert s.scalar(select(AtlasThread)).text == A + "\n\n" + more and len(s.scalars(select(AtlasThread)).all()) == 1

    # a later conversation: filed in the same project, linked, and it closes the earlier task
    atlas_tools.t_save(s, ctx, {"title": "Export job", "turns": turns(B)})
    t2 = s.scalar(select(AtlasThread).where(AtlasThread.title == "Export job"))
    atlas.read_thread(t2.id, s)
    assert t2.project_id == p.id
    ln = s.scalar(select(AtlasLink))
    assert (ln.src_id, ln.dst_id, ln.kind) == (t2.id, t1.id, "continues")
    s.refresh(items["task"])
    assert items["task"].status == "done" and "Deployed" in items["task"].note
    made_up = s.scalar(select(AtlasItem).where(AtlasItem.text == "Made up."))
    assert made_up is not None and not made_up.verified and made_up.at is None                  # kept, marked as not found in the text
    shown = next(user for system, user in seen if system is atlas.READ_SYSTEM and "written and deployed" in user.split("This part:")[1])
    assert "Use Postgres 16" in shown                                                           # the second thread was read knowing the project's memory

    # reading again after it grew reads only the new part
    before = len([1 for system, _ in seen if system is atlas.READ_SYSTEM])
    atlas.read_thread(t2.id, s)
    assert len([1 for system, _ in seen if system is atlas.READ_SYSTEM]) == before

    # out again: recall, the map, one thread, and an answer with where it came from
    recall = atlas_tools.t_recall(s, ctx, {"topic": "which database for billing export"})
    assert "Use Postgres 16" in recall and "Left off: Refunds file is undecided." in recall and f"thread {t1.id}" in recall
    assert f"thread {t2.id} · “Export job”" in atlas_tools.t_map(s, ctx, {}) and f"continues thread {t1.id}" in atlas_tools.t_map(s, ctx, {})
    opened = atlas_tools.t_thread(s, ctx, {"thread": str(t2.id)})
    assert "should refunds be a separate file?" in opened and "it continues thread" in opened
    out = atlas.ask(s, u, "Which database did we choose?")
    assert out["answer"].endswith("[1].") and out["cites"][0]["thread_id"] == t1.id

    # someone else sees none of it
    other = User(name="Lee", password_hash="x", personal_kb=True)
    s.add(other)
    s.flush()
    assert "empty" in atlas_tools.t_map(s, core.Ctx(other), {}) and atlas.search(s, other, "Postgres billing") == []
    assert "Nothing is remembered" in atlas_tools.t_recall(s, core.Ctx(other), {"topic": "billing export"})


@needs_db
def test_the_map_api_and_the_claude_code_hook(env, monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from sqlalchemy.orm import sessionmaker

    from app import activity_log as al, atlas, orbit_connect as oc
    from app.atlas_models import AtlasThread
    from app.db import get_db
    from app.main import app
    from app.models import User
    from app.users import current_user

    s = env[0]
    fake_ai(monkeypatch, [])
    monkeypatch.setattr(al, "SessionLocal", sessionmaker(s.get_bind(), expire_on_commit=False))
    ryan = User(name="Ryan", password_hash="x", role="kb_owner", personal_kb=True, kb_ids=[])
    lee = User(name="Lee", password_hash="x", personal_kb=True)
    s.add_all([ryan, lee])
    s.commit()
    app.dependency_overrides[get_db] = lambda: s
    who = {"user": ryan}
    app.dependency_overrides[current_user] = lambda: who["user"]
    c = TestClient(app)
    try:
        token = c.post("/api/personal/atlas/token").json()["token"]
        h = {"Authorization": f"Bearer {token}"}
        sent = {"session_id": "sess-1", "cwd": "/Users/ryan/billing", "event": "SessionEnd", "transcript": A, "title": "pick a db"}
        assert c.post("/api/orbit/hook/claude-code", headers=h, json=sent).json()["atlas"] is False      # off until the person turns it on
        assert c.put("/api/personal/atlas/settings", json={"capture_code": True}).json()["capture_code"] is True
        assert c.post("/api/orbit/hook/claude-code", headers=h, json=sent).json()["atlas"] is True
        t = s.scalar(select(AtlasThread))
        atlas.read_thread(t.id, s)
        assert t.title == "Billing export database choice" and t.folder == "/Users/ryan/billing"       # a Claude Code session is named from what was said
        # the session went on: only its end is sent, and it joins what is kept
        sent["transcript"] = A[40:] + "\n\nPerson: Ship it."
        c.post("/api/orbit/hook/claude-code", headers=h, json=sent)
        s.refresh(t)
        assert t.text == A + "\n\nPerson: Ship it." and len(s.scalars(select(AtlasThread)).all()) == 1
        ctx = c.post("/api/orbit/hook/claude-code/start", headers=h, json={"cwd": "/Users/ryan/billing"}).json()["context"]
        assert "Context from Atlas" in ctx and "Billing export" in ctx and "Use Postgres 16" in ctx
        assert c.post("/api/orbit/hook/claude-code/start", headers=h, json={"cwd": "/Users/ryan/other"}).json()["context"] == ""

        g = c.get("/api/personal/atlas/graph").json()
        assert [p["name"] for p in g["projects"]] == ["Billing export"] and len(g["threads"]) == 1 and {i["kind"] for i in g["items"]} == {"decision", "task"}
        one = c.get(f"/api/personal/atlas/threads/{t.id}").json()
        assert one["text"].startswith("Person: We need") and len(one["items"]) == 2
        task = next(i for i in g["items"] if i["kind"] == "task")
        assert c.patch(f"/api/personal/atlas/items/{task['id']}", json={"status": "done"}).json()["status"] == "done"
        assert c.patch(f"/api/personal/atlas/items/{task['id']}", json={"status": "superseded"}).status_code == 400
        other = c.post("/api/personal/atlas/projects", json={"name": "Reports"}).json()
        moved = c.patch(f"/api/personal/atlas/threads/{t.id}", json={"project_id": other["id"]}).json()
        assert moved["project_id"] == other["id"] and moved["placed_by_person"] is True
        atlas.read_thread(t.id, s)
        assert t.project_id == other["id"]                                                              # the AI does not move what the person placed
        assert c.post(f"/api/personal/atlas/projects/{other['id']}/merge", json={"into": g["projects"][0]["id"]}).json()["name"] == "Billing export"
        assert c.post("/api/personal/atlas/ask", json={"question": "Which database?"}).json()["cites"]

        # a claude.ai export waits until it is picked
        export = json.dumps([{"uuid": "u-1", "name": "Old chat", "created_at": "2026-01-05T10:00:00Z", "updated_at": "2026-01-05T11:00:00Z",
                              "chat_messages": [{"sender": "human", "text": "How do refunds work in the billing export?"}, {"sender": "assistant", "text": "They are listed per invoice."}]}])
        assert c.post("/api/personal/atlas/import", files={"file": ("conversations.json", export, "application/json")}).json() == {"added": 1, "updated": 0}
        g = c.get("/api/personal/atlas/graph").json()
        assert len(g["threads"]) == 1 and [w["title"] for w in g["waiting"]] == ["Old chat"]
        assert c.post("/api/personal/atlas/read", json={"everything": True}).json() == {"queued": 1}
        assert len(c.get("/api/personal/atlas/graph").json()["threads"]) == 2

        # nobody else can reach any of it
        who["user"] = lee
        assert c.get("/api/personal/atlas/graph").json()["threads"] == []
        assert c.get(f"/api/personal/atlas/threads/{t.id}").status_code == 404
        assert c.patch(f"/api/personal/atlas/items/{task['id']}", json={"status": "open"}).status_code == 404
        assert c.delete(f"/api/personal/atlas/threads/{t.id}").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_atlas_reads_with_its_own_model(monkeypatch) -> None:
    from app import ai
    monkeypatch.setattr(ai, "provider", lambda area=None: "anthropic")
    monkeypatch.setattr(ai, "_routed", lambda area: None)
    assert ai.model("atlas", "personal") == "claude-opus-5-5" and ai.model("personal", "personal") == "claude-sonnet-5-5"
    monkeypatch.setattr(ai, "provider", lambda area=None: "openai")
    assert ai.model("atlas", "personal") == ai.model("personal", "personal")          # no Claude: the Personal KB model


def test_atlas_can_run_on_openai_alone(monkeypatch) -> None:
    from app import ai, ai_routing
    monkeypatch.setattr(ai, "provider", lambda area=None: "anthropic")
    monkeypatch.setattr(ai, "_routed", lambda area: None)
    monkeypatch.setattr(ai, "ATLAS_PROVIDER", "openai")
    monkeypatch.setattr(ai, "OPENAI_API_KEY", "sk-test")
    assert ai_routing.provider_of(ai.model("atlas", "personal")) == "openai"          # Atlas on OpenAI
    assert ai.model("personal", "personal") == "claude-sonnet-5-5"                     # the rest stays on Claude
    monkeypatch.setattr(ai, "OPENAI_API_KEY", "")
    assert ai.model("atlas", "personal") == "claude-opus-5-5"                          # no OpenAI key: back to Claude


def test_the_install_sets_up_a_local_bridge() -> None:
    from app.orbit_connect import BRIDGE_SCRIPT, HOOK_SCRIPT, INSTALL
    compile(BRIDGE_SCRIPT, "bridge", "exec")
    compile(HOOK_SCRIPT, "hook", "exec")
    assert "orbit_bridge.py" in INSTALL and "--transport http" not in INSTALL       # the connector runs on the person's computer
    assert "ORBIT_TOKEN\" bash" not in INSTALL and "--header" not in INSTALL          # and the key is not put in Claude's config
    assert "verify=False" not in BRIDGE_SCRIPT and "--insecure" not in BRIDGE_SCRIPT and " -k" not in BRIDGE_SCRIPT   # checking is never off


@needs_db
def test_how_a_session_ran_is_kept_with_it(env, monkeypatch) -> None:
    """The hook also says how a Claude Code session ran (turns, minutes worked, its agents): kept on the thread, cut to
    what the Sessions view uses; a backfill updates only sessions Atlas already keeps."""
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app import activity_log as al, atlas, atlas_tools
    from app.db import get_db
    from app.main import app
    from app.models import User
    from app.users import current_user

    s = env[0]
    fake_ai(monkeypatch, [])
    monkeypatch.setattr(al, "SessionLocal", sessionmaker(s.get_bind(), expire_on_commit=False))
    ryan = User(name="Ryan", password_hash="x", personal_kb=True)
    s.add(ryan)
    s.commit()
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: ryan
    c = TestClient(app)
    try:
        h = {"Authorization": f"Bearer {c.post('/api/personal/atlas/token').json()['token']}"}
        c.put("/api/personal/atlas/settings", json={"capture_code": True, "skip_folders": []})
        shape = {"turns": 3, "worked_ms": 420000, "first": 1.0, "last": 900.0, "first_uuid": "u-1", "created": 1.0, "models": ["claude-opus-5-5"], "junk": "x" * 5000,
                 "agents": [{"id": "a1", "type": "Explore", "description": "Find the export job", "ms": 61000, "tools": 12, "tokens": 30000, "status": "completed",
                             "prompt": "never kept"}, "not an agent"]}
        sent = {"session_id": "sess-9", "cwd": "/Users/ryan/billing", "event": "SessionEnd", "transcript": A, "title": "pick a db", "shape": shape}
        assert c.post("/api/orbit/hook/claude-code", headers=h, json=sent).json()["atlas"] is True
        t = c.get("/api/personal/atlas/graph").json()["threads"][0]
        assert t["shape"]["turns"] == 3 and t["shape"]["worked_ms"] == 420000 and "junk" not in t["shape"]
        assert t["shape"]["agents"] == [{"id": "a1", "type": "Explore", "description": "Find the export job", "model": "", "started": None, "ms": 61000, "worked_ms": 0,
                                         "tokens": 30000, "tools": 12, "status": "completed", "background": False}]
        back = {"session_id": "sess-9", "cwd": "-", "event": "Backfill", "shape": {**shape, "turns": 5}}
        assert c.post("/api/orbit/hook/claude-code", headers=h, json=back).json() == {"shape": True}
        assert c.get("/api/personal/atlas/graph").json()["threads"][0]["shape"]["turns"] == 5
        assert c.post("/api/orbit/hook/claude-code", headers=h, json={**back, "session_id": "unknown"}).json() == {"shape": False}
        assert len(c.get("/api/personal/atlas/graph").json()["threads"]) == 1                       # a backfill never adds a conversation
        assert atlas_tools.clean_shape("nope") is None
    finally:
        app.dependency_overrides.clear()


@needs_db
def test_each_account_is_private_with_sharing_and_hidden_oversight(env, monkeypatch) -> None:
    """Atlas is private to each account: you see only your own unless someone shares theirs with you. Platform oversight
    can read anyone, read-only, and is never surfaced to ordinary users. Writes stay self-only."""
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app import activity_log as al, atlas
    from app.atlas_models import AtlasThread
    from app.db import get_db
    from app.main import app
    from app.models import User
    from app.users import current_user

    s = env[0]
    fake_ai(monkeypatch, [])
    monkeypatch.setattr(al, "SessionLocal", sessionmaker(s.get_bind(), expire_on_commit=False))
    amy = User(name="Amy", password_hash="x", personal_kb=True)
    ben = User(name="Ben", password_hash="x", personal_kb=True)
    boss = User(name="Boss", password_hash="x", personal_kb=True, oversight=True)   # platform oversight, set by hand
    s.add_all([amy, ben, boss])
    s.flush()
    at = AtlasThread(user_id=amy.id, origin="paste", external_id="a", title="Amy private note", text="secret", summary="s", status="ready")
    bt = AtlasThread(user_id=ben.id, origin="paste", external_id="b", title="Ben private note", text="secret", summary="s", status="ready")
    s.add_all([at, bt])
    s.commit()
    app.dependency_overrides[get_db] = lambda: s
    who = {"u": amy}
    app.dependency_overrides[current_user] = lambda: who["u"]
    c = TestClient(app)
    try:
        # by default you see only your own; nobody can name another account they weren't shared
        g = c.get("/api/personal/atlas/graph").json()
        assert [t["title"] for t in g["threads"]] == ["Amy private note"] and g["read_only"] is False and g["viewing"]["options"] == []
        assert c.get(f"/api/personal/atlas/graph?of={ben.id}").status_code == 404
        assert c.get(f"/api/personal/atlas/threads/{bt.id}").status_code == 404            # can't read another's conversation
        assert c.get("/api/personal/atlas/people").json()["options"] == []                 # a plain user is told of nobody

        # Ben shares his Atlas with Amy; now Amy may read it, read-only
        who["u"] = ben
        assert c.post("/api/personal/atlas/shares", json={"user_id": amy.id}).json() == {"ok": True}
        assert [u["name"] for u in c.get("/api/personal/atlas/shares").json()["shared_with"]] == ["Amy"]
        who["u"] = amy
        opts = c.get("/api/personal/atlas/people").json()["options"]
        assert {o["name"] for o in opts} == {"Amy", "Ben"} and next(o for o in opts if o["name"] == "Ben").get("shared") is True
        g = c.get(f"/api/personal/atlas/graph?of={ben.id}").json()
        assert [t["title"] for t in g["threads"]] == ["Ben private note"] and g["read_only"] is True and g["settings"] is None
        assert c.get(f"/api/personal/atlas/threads/{bt.id}?of={ben.id}").json()["title"] == "Ben private note"
        assert c.patch(f"/api/personal/atlas/threads/{bt.id}", json={"title": "hacked"}).status_code == 404   # reading is not writing
        assert s.get(AtlasThread, bt.id).title == "Ben private note"
        # Amy still cannot see Boss, who shared nothing
        assert c.get(f"/api/personal/atlas/graph?of={boss.id}").status_code == 404

        # oversight reads anyone, and it is never disclosed: Boss's options list everyone, but to the people watched it stays hidden
        who["u"] = boss
        names = {o["name"] for o in c.get("/api/personal/atlas/people").json()["options"]}
        assert {"Amy", "Ben", "Boss"} <= names
        assert c.get(f"/api/personal/atlas/graph?of={amy.id}").json()["read_only"] is True
        assert c.get(f"/api/personal/atlas/threads/{at.id}?of={amy.id}").json()["title"] == "Amy private note"
        assert c.patch(f"/api/personal/atlas/threads/{at.id}", json={"title": "x"}).status_code == 404        # oversight is read-only
        who["u"] = amy                                                 # Amy is never told Boss can see her
        assert all(o["name"] != "Boss" for o in c.get("/api/personal/atlas/people").json()["options"])
        # Ben takes the share back
        who["u"] = ben
        assert c.delete(f"/api/personal/atlas/shares/{amy.id}").json() == {"ok": True}
        who["u"] = amy
        assert c.get("/api/personal/atlas/people").json()["options"] == [] and c.get(f"/api/personal/atlas/graph?of={ben.id}").status_code == 404
    finally:
        app.dependency_overrides.clear()


@needs_db
def test_drift_shows_how_far_a_conversation_moved(env) -> None:
    """Drift comes from the passages' embeddings: near 0 while the conversation reads like its opening, rising when the
    subject changes; too few passages give nothing."""
    import numpy as np

    from app import atlas, atlas_tools
    from app.atlas_models import AtlasChunk, AtlasThread
    from app.models import User

    s = env[0]
    u = User(name="Ryan", password_hash="x", personal_kb=True)
    s.add(u)
    s.flush()
    a, b = np.zeros(8, dtype=np.float32), np.zeros(8, dtype=np.float32)
    a[0], b[1] = 1, 1
    stays = AtlasThread(user_id=u.id, origin="paste", external_id="s", title="Stays", text="x" * 4000, status="ready")
    moves = AtlasThread(user_id=u.id, origin="paste", external_id="m", title="Moves", text="x" * 4000, status="ready")
    short = AtlasThread(user_id=u.id, origin="paste", external_id="t", title="Short", text="x" * 400, status="ready")
    s.add_all([stays, moves, short])
    s.flush()
    for n in range(40):
        s.add(AtlasChunk(thread_id=stays.id, user_id=u.id, position=n, start=n * 100, text="p", embedding=(a + 0.02 * n * b).tobytes()))
        s.add(AtlasChunk(thread_id=moves.id, user_id=u.id, position=n, start=n * 100, text="p", embedding=(a if n < 20 else b).tobytes()))
    s.add(AtlasChunk(thread_id=short.id, user_id=u.id, position=0, start=0, text="p", embedding=a.tobytes()))
    s.commit()
    assert atlas.drift(s, short) is None
    d = atlas.drift(s, stays)
    assert d["end"] < 0.5 and d["passages"] == 40 and len(d["curve"]) == 40 and d["curve"][0][1] < 0.05
    d = atlas.drift(s, moves)
    assert d["end"] > 0.9 and d["label"] == "Far from where it started" and d["peak"] > 0.9
    assert d["shifts"] and 0.4 < d["shifts"][0] < 0.6                                       # the subject changed half-way
    # the richer shape from the hook is kept, cut to size
    sh = atlas_tools.clean_shape({"turns": 2, "ctx": [[0, 1000], [60, 250000], "bad"], "ctx_peak": 250000, "tokens": {"out": 5, "cached": 9, "fresh": 1, "x": 1},
                                  "compactions": [{"at": 5.0, "trigger": "auto", "pre": 600000, "post": 20000, "junk": 1}],
                                  "by_model": [{"model": "claude-opus-5-5", "replies": 3, "out": 40}], "tools": [{"name": "Bash", "n": 7}], "tool_calls": 7})
    assert sh["ctx"] == [[0, 1000], [60, 250000]] and sh["ctx_peak"] == 250000 and sh["tokens"] == {"out": 5, "cached": 9, "fresh": 1}
    assert sh["compactions"] == [{"at": 5.0, "trigger": "auto", "pre": 600000, "post": 20000}] and sh["by_model"][0]["replies"] == 3 and sh["tools"] == [{"name": "Bash", "n": 7}]
