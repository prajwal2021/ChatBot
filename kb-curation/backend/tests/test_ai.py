"""The provider switch: Claude or OpenAI behind one call."""
from __future__ import annotations

import pytest


def test_the_provider_follows_the_setting_and_the_keys(monkeypatch) -> None:
    from app import ai

    monkeypatch.setattr(ai, "ANTHROPIC_API_KEY", "a")
    monkeypatch.setattr(ai, "OPENAI_API_KEY", "o")
    monkeypatch.setattr(ai, "AI_PROVIDER", "anthropic")
    assert ai.provider() == "anthropic" and ai.model() == "claude-opus-5-5" and ai.model("small") == "claude-haiku-5-5"
    assert ai.model("personal") == "claude-sonnet-5-5"            # Personal KB chats: Sonnet, whatever the main model is
    monkeypatch.setattr(ai, "AI_PROVIDER", "openai")
    assert ai.provider() == "openai" and ai.model("small") == ai.CATEGORIZE_MODEL
    monkeypatch.setattr(ai, "OPENAI_API_KEY", "")                 # the provider asked for has no key: use the one that has
    assert ai.provider() == "anthropic"
    monkeypatch.setattr(ai, "ANTHROPIC_API_KEY", "")
    assert ai.provider() == "" and not ai.enabled()
    with pytest.raises(ai.AIError):
        ai.ask("s", [{"role": "user", "content": "hi"}])


def test_json_is_read_with_or_without_a_fence() -> None:
    from app import ai

    assert ai.parse_json('{"a": 1}') == {"a": 1}
    assert ai.parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert ai.parse_json('Here it is: {"a": {"b": 2}} done') == {"a": {"b": 2}}
    for bad in ("", "no json", "[1, 2]", '{"a": '):
        with pytest.raises(ai.AIError) as e:
            ai.parse_json(bad)
        assert e.value.retry


class _Block:
    def __init__(self, type: str, text: str = ""):
        self.type, self.text = type, text


class _Reply:
    def __init__(self, text: str, stop: str = "end_turn"):
        self.content, self.stop_reason = [_Block("thinking"), _Block("text", text)], stop


class _Messages:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def create(self, **kw):
        self.calls.append(kw)
        return self.reply


class _Client:
    def __init__(self, reply):
        self.messages = _Messages(reply)
        self.beta = type("Beta", (), {"messages": _Messages(reply)})()


def _claude(monkeypatch, reply):
    from app import ai

    c = _Client(reply)
    monkeypatch.setattr(ai, "ANTHROPIC_API_KEY", "a")
    monkeypatch.setattr(ai, "AI_PROVIDER", "anthropic")
    monkeypatch.setattr(ai, "_claude", c)
    return ai, c


def test_a_claude_request_is_shaped_for_the_model(monkeypatch) -> None:
    ai, c = _claude(monkeypatch, _Reply('{"ok": true}'))
    history = [{"role": "assistant", "content": "left over"}, {"role": "user", "content": "q1"}, {"role": "assistant", "content": ""},
               {"role": "user", "content": "q2"}]
    assert ai.ask("rules", history, max_tokens=1000, want_json=True) == '{"ok": true}'
    kw = c.beta.messages.calls[0]                                  # Opus: its own safety-fallback route, thinking left on
    assert kw["model"] == "claude-opus-5-5" and kw["fallbacks"] == "default" and "thinking" not in kw and "temperature" not in kw
    assert kw["max_tokens"] > 1000 and kw["output_config"] == {"effort": ai.ANTHROPIC_EFFORT}
    assert kw["system"].startswith("rules") and "JSON object only" in kw["system"]
    assert kw["messages"] == [{"role": "user", "content": "q1"}, {"role": "user", "content": "q2"}]    # opens with the user, no empty turns

    assert ai.ask_json("rules", "q", kind="small", max_tokens=200) == {"ok": True}
    kw = c.messages.calls[0]                                       # Haiku: a quick job, no thinking
    assert kw["model"] == "claude-haiku-5-5" and kw["thinking"] == {"type": "disabled"} and kw["max_tokens"] == 200


def test_a_declined_or_cut_off_answer_is_an_error(monkeypatch) -> None:
    ai, _ = _claude(monkeypatch, _Reply("", "refusal"))
    with pytest.raises(ai.AIError, match="declined"):
        ai.ask("s", [{"role": "user", "content": "q"}])
    ai, _ = _claude(monkeypatch, _Reply("half an ans", "max_tokens"))
    with pytest.raises(ai.AIError, match="cut off"):
        ai.ask("s", [{"role": "user", "content": "q"}])


def test_proposals_retry_only_what_can_get_better(monkeypatch) -> None:
    from app import ai, sn_ai

    monkeypatch.setattr(sn_ai.time, "sleep", lambda s: None)
    calls = []

    def flaky(system, user, timeout=180, **kw):
        calls.append(1)
        if len(calls) < 3:
            raise ai.AIError("busy", retry=True)
        return {"affected": []}
    monkeypatch.setattr(ai, "ask_json", flaky)
    assert sn_ai._chat("s", "u") == {"affected": []} and len(calls) == 3

    def refused(system, user, timeout=180, **kw):
        calls.append(1)
        raise ai.AIError("declined")
    monkeypatch.setattr(ai, "ask_json", refused)
    with pytest.raises(sn_ai.AIError):
        sn_ai._chat("s", "u")
    assert len(calls) == 4                                         # asked once, not three times
