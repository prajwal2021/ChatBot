"""The Personal KB assistant: its tool loop, clarifying questions, notes, edits and the streamed chat endpoint.
The model is a script (a fake step function), so nothing here calls an AI provider."""
from __future__ import annotations

import json

import numpy as np
from conftest import needs_db


def test_validation_and_history() -> None:
    from app import assistant as asst

    assert asst.valid("search_sources", {"query": "x"}) is None
    assert asst.valid("search_sources", {}) == "query is missing."
    assert asst.valid("read_source", {"source_id": "3"}) == "source_id should be an integer."
    assert asst.valid("read_source", {"source_id": True}) == "source_id should be an integer."
    assert asst.valid("search_sources", {"query": "x", "source_ids": ["a"]}) == "source_ids should be a list of numbers."
    assert asst.valid("ask_user", {"question": "Which?", "options": []}) is not None
    assert asst.valid("nope", {}) == "There is no tool called nope."
    past = [{"role": "assistant", "content": "hello"},                       # a chat must open with the person
            {"role": "user", "content": "How many days? "},
            {"role": "assistant", "content": "Twelve [1][2].", "meta": {}},
            {"role": "assistant", "content": "Which policy?", "meta": {"ask": {"question": "Which policy?", "options": ["Staff", "Faculty"]}}}]
    h = asst.history(past)
    assert h[0] == {"role": "user", "content": "How many days?"}
    assert h[1]["content"] == "Twelve ."                                     # old citation numbers are dropped
    assert "Options offered: Staff; Faculty" in h[2]["content"]


def script(*steps):
    """A fake model: each item is (text, [(tool, args), ...]); it records what it was sent."""
    from app.assistant import Step

    seen: list = []

    def step(model, system, msgs, names):
        seen.append({"system": system, "msgs": list(msgs), "names": list(names)})
        text, calls = steps[len(seen) - 1]
        for piece in (text[:5], text[5:]) if text else ():
            if piece:
                yield "text", piece
        cs = [(f"c{len(seen)}{i}", n, a) for i, (n, a) in enumerate(calls)]
        yield "final", Step(text=text, calls=cs, stop="tools" if cs else "end", raw={"role": "assistant", "content": text or "(tools)"})
    return step, seen


def results(rs):
    return [{"role": "user", "content": "\n".join(out for _, out, _ in rs)}]


@needs_db
def test_assistant_chat(env, monkeypatch, tmp_path) -> None:
    from fastapi.testclient import TestClient

    from app import ai, assistant as asst, personal as pk
    from app.db import get_db
    from app.main import app
    from app.models import PkMessage, PkSource, User
    from app.users import current_user

    s = env[0]
    pat, lee = User(name="Pat", password_hash="x", is_admin=True), User(name="Lee", password_hash="x", personal_kb=True)
    s.add_all([pat, lee])
    s.commit()
    who = {"u": pat}
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: who["u"]

    class Same:                                                              # the stream's own session is the test session
        def __getattr__(self, name):
            return (lambda: None) if name == "close" else getattr(s, name)
    monkeypatch.setattr(pk, "SessionLocal", Same)
    monkeypatch.setattr(asst, "SessionLocal", Same)
    monkeypatch.setattr(pk, "start", pk.process)
    monkeypatch.setattr(pk, "DATA_DIR", tmp_path)
    monkeypatch.setattr(pk, "embed", lambda texts: [np.asarray([1.0, ("leave" in t.lower()) + 0.1], dtype=np.float32) for t in texts])
    monkeypatch.setattr(ai, "provider", lambda area=None: "openai")
    monkeypatch.setattr(ai, "model", lambda kind="main", area=None: "gpt-test")
    monkeypatch.setattr(asst, "after", lambda q, a, title=False: ({"ask": {"question": "Which dates?", "options": ["Next week", "In June"], "multiple": False}}
                        if a.endswith("?") else {"followups": ["What about part-time staff?"]}) | ({"title": "Staff leave days"} if title else {}))
    c = TestClient(app)

    def chat(path, body):
        r = c.post(path, json=body)
        assert r.status_code == 200, r.text
        assert r.headers["x-accel-buffering"] == "no"
        return [json.loads(line[6:]) for line in r.text.split("\n\n") if line.startswith("data: ")]

    try:
        pid = c.post("/api/personal/projects", json={"name": "Handbook", "description": "HR rules", "members": [{"user_id": lee.id}]}).json()["id"]
        P = f"/api/personal/projects/{pid}"
        leave = c.post(f"{P}/sources/note", json={"title": "Leave policy", "content": "Staff get 12 days of leave each year.\n\n" + "More text. " * 300}).json()["id"]
        c.post(f"{P}/sources/note", json={"title": "Parking", "content": "The garage opens at 6 am."})

        # 1. it searches, reads, and answers with a citation; the answer streams; steps and citations are saved
        step, seen = script(("", [("search_sources", {"query": "leave days"}), ("read_source", {"source_id": leave})]),
                            ("Staff get **12 days** [1]. Not real [9].", []))
        monkeypatch.setattr(asst, "_openai_step", step)
        monkeypatch.setattr(asst, "_openai_results", results)
        evs = chat(f"{P}/chat", {"question": "How much leave do staff get?"})
        kinds = [e["type"] for e in evs]
        assert kinds[:4] == ["step", "step", "step", "step"] and "text" in kinds and kinds[-3:] == ["done", "title", "followups"]
        assert next(e for e in evs if e["type"] == "title")["chat"]["title"] == "Staff leave days"     # a new chat gets a short title
        assert evs[0] == {"type": "step", "id": "s1", "tool": "search_sources", "label": "Searching for “leave days”", "status": "running"}
        assert evs[3]["label"] == "Reading “Leave policy”" and evs[3]["status"] == "done" and evs[3]["detail"].startswith("passages 1–")
        assert "".join(e["delta"] for e in evs if e["type"] == "text") == "Staff get **12 days** [1]. Not real [9]."
        sys0 = seen[0]["system"]
        assert "Handbook" in sys0 and "HR rules" in sys0 and "[source " in sys0 and "Leave policy" in sys0 and "Pat" in sys0
        assert seen[0]["names"] == ["search_sources", "list_sources", "read_source", "search_platform", "read_article", "ask_user", "save_note"]
        assert "Staff get 12 days" in seen[1]["msgs"][-1]["content"] and "[1] From “Leave policy”" in seen[1]["msgs"][-1]["content"]
        done = next(e for e in evs if e["type"] == "done")
        m = done["message"]
        assert [x["n"] for x in m["citations"]] == [1] and m["citations"][0]["source_id"] == leave      # [9] was never shown: dropped
        assert [x["tool"] for x in m["meta"]["steps"]] == ["search_sources", "read_source"]
        assert m["meta"]["run"]["model"] == "gpt-test" and m["meta"]["run"]["calls"] == 2 and m["meta"]["run"]["ms"] >= 0      # how the answer was made
        cid = done["chat"]["id"]
        assert done["question"]["content"] == "How much leave do staff get?" and done["question"]["id"] < m["id"]
        assert c.get(f"{P}/chats/{cid}").json()["messages"][1]["meta"]["followups"] == ["What about part-time staff?"]

        # 2. an unclear request: it asks, with options; the turn ends there and no follow-ups are suggested
        step, seen = script(("", [("ask_user", {"question": "Staff or faculty?", "options": ["Staff", "Faculty", ""]})]))
        monkeypatch.setattr(asst, "_openai_step", step)
        evs = chat(f"{P}/chat", {"question": "And the other group?", "chat_id": cid})
        m = next(e for e in evs if e["type"] == "done")["message"]
        assert m["content"] == "Staff or faculty?" and m["meta"]["ask"] == {"question": "Staff or faculty?", "options": ["Staff", "Faculty"], "multiple": False}
        assert "followups" not in [e["type"] for e in evs] and "title" not in [e["type"] for e in evs]   # not a new chat: title kept
        assert [x["role"] for x in seen[0]["msgs"]] == ["user", "assistant", "user"]                    # the chat so far went along

        # 2b. it asked in its text instead of with the tool: its likely replies come as buttons
        step, _ = script(("Which dates do you want off?", []))
        monkeypatch.setattr(asst, "_openai_step", step)
        evs = chat(f"{P}/chat", {"question": "Draft my leave request", "chat_id": cid})
        assert evs[-1]["type"] == "ask" and evs[-1]["ask"]["options"] == ["Next week", "In June"]
        assert c.get(f"{P}/chats/{cid}").json()["messages"][-1]["meta"]["ask"]["question"] == "Which dates?"

        # 3. it saves a note when asked; the note is indexed in the project
        step, _ = script(("", [("save_note", {"title": "Leave summary", "content": "12 days a year."})]), ("Saved it.", []))
        monkeypatch.setattr(asst, "_openai_step", step)
        evs = chat(f"{P}/chat", {"question": "Save that as a note", "chat_id": cid})
        note = next(e for e in evs if e["type"] == "note")["source"]
        assert s.get(PkSource, note["id"]).title == "Leave summary" and s.get(PkSource, note["id"]).status == "ready"

        # 4. edit an earlier message: it and everything after are replaced
        msgs = c.get(f"{P}/chats/{cid}").json()["messages"]
        assert len(msgs) == 8
        step, seen = script(("Fine.", []))
        monkeypatch.setattr(asst, "_openai_step", step)
        chat(f"{P}/chat", {"question": "Faculty, please", "chat_id": cid, "replace_from": msgs[2]["id"]})
        after = c.get(f"{P}/chats/{cid}").json()["messages"]
        assert [x["content"] for x in after] == [msgs[0]["content"], msgs[1]["content"], "Faculty, please", "Fine."]
        assert [x["role"] for x in seen[0]["msgs"]] == ["user", "assistant", "user"]
        assert c.post(f"{P}/chat", json={"question": "x", "chat_id": cid, "replace_from": after[1]["id"]}).status_code == 400   # not a question

        # 4b. thumbs up or down on your own answer, kept in its meta; taken back with null
        mid = after[-1]["id"]
        r = c.put(f"/api/personal/messages/{mid}/feedback", json={"rating": "down", "note": "Wrong year"})
        assert r.status_code == 200 and r.json()["feedback"]["rating"] == "down"
        assert c.get(f"{P}/chats/{cid}").json()["messages"][-1]["meta"]["feedback"]["note"] == "Wrong year"
        assert c.put(f"/api/personal/messages/{mid}/feedback", json={"rating": None}).json() == {"feedback": None}
        assert c.put(f"/api/personal/messages/{after[-2]['id']}/feedback", json={"rating": "up"}).status_code == 404   # a question, not an answer

        # 5. a member without Add files can't have notes saved; someone else's chat can't be continued
        who["u"] = lee
        step, seen = script(("Hi.", []))
        monkeypatch.setattr(asst, "_openai_step", step)
        chat(f"{P}/chat", {"question": "hello"})
        assert "save_note" not in seen[0]["names"]
        assert c.post(f"{P}/chat", json={"question": "x", "chat_id": cid}).status_code == 404
        assert c.post(f"{P}/chat", json={"question": "  "}).status_code == 400
        assert c.put(f"/api/personal/messages/{mid}/feedback", json={"rating": "up"}).status_code == 404       # Pat's answer, not Lee's

        # 6. a failure from the AI is reported in the stream, and nothing is saved
        def broken(*a):
            raise ai.AIError("OpenAI answered 500.")
            yield  # noqa: unreachable  make it a generator
        monkeypatch.setattr(asst, "_openai_step", broken)
        n = s.query(PkMessage).count()
        evs = chat(f"{P}/chat", {"question": "anything"})
        assert evs == [{"type": "error", "detail": "The AI did not answer (OpenAI answered 500.). Try again in a moment."}]
        assert s.query(PkMessage).count() == n
    finally:
        app.dependency_overrides.clear()


def _sse(*events) -> bytes:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def test_claude_step_wire_format(monkeypatch) -> None:
    """The Claude step against a simulated API stream: what is sent, what is read, and that the reply (thinking with its
    signature, the tool call) goes back unchanged with the tool results."""
    import anthropic
    import httpx2

    from app import ai, assistant as asst

    sent: list = []
    usage = {"input_tokens": 10, "output_tokens": 1}
    first = _sse({"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": [],
                                                       "stop_reason": None, "stop_sequence": None, "usage": usage}},
                 {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
                 {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Check the leave policy."}},
                 {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig123"}},
                 {"type": "content_block_stop", "index": 0},
                 {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "toolu_1", "name": "search_sources", "input": {}}},
                 {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"query": "le'}},
                 {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": 'ave days"}'}},
                 {"type": "content_block_stop", "index": 1},
                 {"type": "message_delta", "delta": {"stop_reason": "tool_use", "stop_sequence": None}, "usage": {"output_tokens": 20}},
                 {"type": "message_stop"})
    second = _sse({"type": "message_start", "message": {"id": "msg_2", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": [],
                                                        "stop_reason": None, "stop_sequence": None, "usage": usage}},
                  {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                  {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Twelve days "}},
                  {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "[1]."}},
                  {"type": "content_block_stop", "index": 0},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 5}},
                  {"type": "message_stop"})

    def handler(req):
        sent.append({"url": str(req.url), "headers": dict(req.headers), "body": json.loads(req.content)})
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=first if len(sent) == 1 else second)
    client = anthropic.Anthropic(api_key="test", http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))
    monkeypatch.setattr(ai, "_anthropic_client", lambda: client)
    monkeypatch.setattr(ai, "_record", lambda *a, **k: None)
    monkeypatch.setattr(asst, "ANTHROPIC_EFFORT", "medium")

    msgs = [{"role": "user", "content": "How much leave?"}]
    evs = list(asst._claude_step("claude-opus-5-5", "SYSTEM", msgs, ["search_sources", "ask_user"]))
    assert evs[0] == ("thinking", "Check the leave policy.")
    step = evs[-1][1]
    assert step.stop == "tools" and step.calls == [("toolu_1", "search_sources", {"query": "leave days"})]
    body = sent[0]["body"]
    assert body["model"] == "claude-opus-5-5" and body["stream"] is True and body["system"] == "SYSTEM"
    assert body["thinking"] == {"type": "adaptive", "display": "summarized"} and body["output_config"] == {"effort": "medium"}
    assert body["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in sent[0]["headers"]["anthropic-beta"]
    assert body["cache_control"] == {"type": "ephemeral"} and "tool_choice" not in body
    assert [t["name"] for t in body["tools"]] == ["search_sources", "ask_user"] and all(t["eager_input_streaming"] for t in body["tools"])

    msgs += [step.raw, *asst._claude_results([("toolu_1", "[1] Staff get 12 days.", False)])]
    evs = list(asst._claude_step("claude-opus-5-5", "SYSTEM", msgs, ["search_sources", "ask_user"]))
    assert [e for e in evs if e[0] == "text"] == [("text", "Twelve days "), ("text", "[1].")]
    assert evs[-1][1].stop == "end" and evs[-1][1].text == "Twelve days [1]."
    back = sent[1]["body"]["messages"]
    assert back[1]["role"] == "assistant"
    assert back[1]["content"][0] == {"type": "thinking", "thinking": "Check the leave policy.", "signature": "sig123"}
    assert back[1]["content"][1] == {"type": "tool_use", "id": "toolu_1", "name": "search_sources", "input": {"query": "leave days"}}
    assert back[2] == {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "[1] Staff get 12 days."}]}


def test_openai_step_wire_format(monkeypatch) -> None:
    import httpx

    from app import ai, assistant as asst

    sent: list = []
    chunks = [{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "read_source", "arguments": '{"source_'}}]}}]},
              {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'id": 7}'}}]}}]},
              {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
              {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 3}}]
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"

    def fake_stream(method, url, json=None, headers=None, timeout=None):
        sent.append(json)
        return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body.encode()))).stream(method, url, json=json)
    monkeypatch.setattr(asst.httpx, "stream", fake_stream)
    monkeypatch.setattr(ai, "_record", lambda *a, **k: None)
    evs = list(asst._openai_step("gpt-4.1", "SYS", [{"role": "user", "content": "hi"}], ["read_source"]))
    step = evs[-1][1]
    assert step.calls == [("call_1", "read_source", {"source_id": 7})] and step.stop == "tools"
    assert step.raw["tool_calls"][0]["function"] == {"name": "read_source", "arguments": '{"source_id": 7}'}
    assert sent[0]["messages"][0] == {"role": "system", "content": "SYS"} and sent[0]["tools"][0]["function"]["name"] == "read_source"
    assert asst._openai_results([("call_1", "text", False)]) == [{"role": "tool", "tool_call_id": "call_1", "content": "text"}]


def test_after_answer(monkeypatch) -> None:
    from app import ai, assistant as asst

    reply = {"asks": True, "question": "Which dates?", "replies": ["Next week", "", "In June"], "followups": ["x"]}
    monkeypatch.setattr(ai, "ask_json", lambda *a, **k: reply)
    assert asst.after("Draft it", "Which dates do you want?") == {"ask": {"question": "Which dates?", "options": ["Next week", "In June"], "multiple": False}}
    assert asst.after("Draft it", "Tell me the dates you want off.") == asst.after("Draft it", "Which dates?")   # asking without a "?" counts
    assert "ask" not in asst.after("Draft it", "Here is a long draft. " * 200)          # a long answer is not a question
    assert "ask" not in asst.after("Draft it", "Hi Sam, I'd like Dec 1-5 off.\n\nLet me know if you'd like any changes!")   # an offer, not a question
    reply.update(asks=False, followups=[])
    assert asst.after("q", "a") == {}
    reply.update(title='"Leave request dates."')
    assert asst.after("q", "a", title=True) == {"title": "Leave request dates"} and asst.after("q", "a") == {}   # only when asked for
    monkeypatch.setattr(ai, "ask_json", lambda *a, **k: (_ for _ in ()).throw(ai.AIError("down")))
    assert asst.after("q", "a") == {}


@needs_db
def test_instant_chat_reads_and_changes_atlas(env, monkeypatch) -> None:
    """New chat with nothing to pick: every project of yours, and your Atlas to read and to change."""
    from fastapi.testclient import TestClient

    from app import ai, assistant as asst, atlas, personal as pk
    from app.atlas_models import AtlasItem, AtlasLink, AtlasProject, AtlasThread
    from app.db import get_db
    from app.main import app
    from app.models import PkChat, User
    from app.users import current_user

    s = env[0]
    pat, lee = User(name="Pat", password_hash="x", personal_kb=True, team_role="member"), User(name="Lee", password_hash="x", personal_kb=True)
    s.add_all([pat, lee])
    s.flush()
    billing = AtlasProject(user_id=pat.id, name="Billing export", summary="The billing export service on Postgres 16.", left_off="Refunds file undecided.")
    s.add(billing)
    s.flush()
    t1 = AtlasThread(user_id=pat.id, origin="paste", external_id="a", title="Database choice", text="Person: use Postgres.", summary="Chose Postgres.",
                     status="ready", project_id=billing.id)
    t2 = AtlasThread(user_id=pat.id, origin="paste", external_id="b", title="Export job", text="Person: the job is deployed.", summary="Job deployed.", status="ready")
    theirs = AtlasThread(user_id=lee.id, origin="paste", external_id="c", title="Lee's notes", text="Person: private.", summary="Private.", status="ready")
    s.add_all([t1, t2, theirs])
    s.flush()
    task = AtlasItem(user_id=pat.id, thread_id=t1.id, kind="task", text="Write the nightly export job.", status="open")
    s.add(task)
    s.commit()
    who = {"u": pat}
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: who["u"]

    class Same:
        def __getattr__(self, name):
            return (lambda: None) if name == "close" else getattr(s, name)
    monkeypatch.setattr(asst, "SessionLocal", Same)
    monkeypatch.setattr(ai, "provider", lambda area=None: "openai")
    monkeypatch.setattr(ai, "model", lambda kind="main", area=None: "gpt-test")
    monkeypatch.setattr(asst, "after", lambda q, a, title=False: {"title": "Close the export task"} if title else {})
    monkeypatch.setattr(atlas, "queue_brief", lambda pid: None)
    monkeypatch.setattr(atlas.pk, "embed", lambda texts: None)
    monkeypatch.setattr(asst, "_openai_results", results)
    c = TestClient(app)

    def chat(body):
        r = c.post("/api/personal/quick/chat", json=body)
        assert r.status_code == 200, r.text
        return [json.loads(line[6:]) for line in r.text.split("\n\n") if line.startswith("data: ")]

    try:
        step, seen = script(("Looking. ", [("atlas_thread", {"thread": str(t1.id)})]),
                            ("", [("atlas_item", {"item": task.id, "status": "done"}), ("atlas_item", {"item": task.id, "status": "answered"}),
                                  ("atlas_set_thread", {"thread": "Export job", "project": "Billing export", "state": "done"}),
                                  ("atlas_link", {"thread": str(t2.id), "other": str(t1.id), "kind": "continues", "why": "Ships the job."}),
                                  ("atlas_thread", {"thread": str(theirs.id)}), ("atlas_set_project", {"project": "Billing export", "name": "Billing"})]),
                            (f"Closed the task [2] (thread {t1.id}).", []))
        monkeypatch.setattr(asst, "_openai_step", step)
        evs = chat({"question": "The export job is done, close its task."})
        assert "atlas_item" in seen[0]["names"] and "atlas_save" not in seen[0]["names"] and "save_note" not in seen[0]["names"]
        assert "Billing export" in seen[0]["system"] and "Refunds file undecided." in seen[0]["system"] and "1 open tasks" in seen[0]["system"]
        got = seen[1]["msgs"][-1]["content"]
        assert f"(item {task.id}) [2]" in got and "(thread %d) · active" % t1.id in got and "[1]" in got       # item numbers to change them, citation numbers to cite them
        said = seen[2]["msgs"][-1]["content"]
        assert "A task can be: open, done, dropped." in said and "No conversation in your Atlas matches" in said      # a wrong status; someone else's thread
        s.expire_all()
        assert s.get(AtlasItem, task.id).status == "done"
        moved = s.get(AtlasThread, t2.id)
        assert moved.project_id == billing.id and moved.state == "done" and moved.placed_by_person
        ln = s.scalars(__import__("sqlalchemy").select(AtlasLink)).one()
        assert (ln.src_id, ln.dst_id, ln.kind) == (t2.id, t1.id, "continues")
        assert s.get(AtlasProject, billing.id).name == "Billing"
        steps = [e for e in evs if e["type"] == "step" and e["status"] != "running"]
        assert [e["status"] for e in steps] == ["done", "done", "error", "done", "done", "error", "done"]
        assert steps[1]["label"] == f"Changing item {task.id} in Atlas"
        done = next(e for e in evs if e["type"] == "done")
        cid = done["chat"]["id"]
        cites = done["message"]["citations"]                                                   # a cited Atlas fact opens its conversation at its words
        assert [(x["n"], x["atlas"], x["source_id"], x["title"]) for x in cites] == [(2, {"thread": t1.id, "item": task.id}, -t1.id, "Database choice")]
        assert s.get(PkChat, cid).about == "me" and s.get(PkChat, cid).project_id is None

        # it is one of your chats: in the side menu as an instant chat, not a Team KB one; it can be opened, renamed, deleted
        row = next(x for x in c.get("/api/personal/chats").json() if x["id"] == cid)
        assert row["quick"] is True and row["team"] is False and row["title"] == "Close the export task"
        assert c.get("/api/personal/team/chats").json() == [] and c.get(f"/api/personal/team/chats/{cid}").status_code == 404
        assert len(c.get(f"/api/personal/quick/chats/{cid}").json()["messages"]) == 2
        assert c.patch(f"/api/personal/quick/chats/{cid}", json={"starred": True}).json()["starred"] is True
        step, seen = script(("Yes.", []))
        monkeypatch.setattr(asst, "_openai_step", step)
        chat({"question": "Is it closed?", "chat_id": cid})
        assert [m["content"] for m in seen[0]["msgs"]][-3:] == ["The export job is done, close its task.", f"Looking. \n\nClosed the task  (thread {t1.id}).", "Is it closed?"]

        who["u"] = lee                                                                         # nobody else's
        assert c.get(f"/api/personal/quick/chats/{cid}").status_code == 404
        assert c.post("/api/personal/quick/chat", json={"question": "hi", "chat_id": cid}).status_code == 404
        who["u"] = pat
        assert c.delete(f"/api/personal/quick/chats/{cid}").json() == {"ok": True}

        # a project chat has no Atlas tools
        names = asst.tool_names(asst.Scope(project_ids=[1], source_ids=None, title="x", note_project=1))
        assert not any(n.startswith("atlas_") for n in names)
    finally:
        app.dependency_overrides.clear()
