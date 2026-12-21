"""One place that talks to the AI, so the provider is a setting: AI_PROVIDER=anthropic (Claude) or openai.

Every caller hands over a system prompt and messages and gets text (or parsed JSON) back. Which model answers is
decided here, by the kind of job:

  main   proposals for articles and Personal KB answers       Claude Opus 5.5   | gpt-4.1
  small  quick yes/no and sorting jobs (old crawler screens)  Claude Haiku 5.5  | gpt-4o-mini

Search indexing (embeddings) is not here and always uses OpenAI: Anthropic has no embeddings API.
"""
from __future__ import annotations

import json
import re
import sys
import time

import httpx

from . import ai_routing
from .ai_usage import record as record_usage

from .config import (AI_PROVIDER, ANTHROPIC_API_KEY, ANTHROPIC_ATLAS_MODEL, ATLAS_OPENAI_MODEL, ATLAS_PROVIDER, ANTHROPIC_EFFORT, ANTHROPIC_MODEL, ANTHROPIC_PERSONAL_MODEL, ANTHROPIC_SMALL_MODEL,
                     CATEGORIZE_MODEL, OPENAI_API_KEY,
                     PERSONAL_MODEL, SN_MODEL)


class AIError(Exception):
    """The AI is off, did not answer, or answered with something unusable. `retry` says whether trying again can help."""

    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.retry = retry


# Which part of KB Curation asked (the calling module): usage records name it, and the Operations Console can
# give each part its own provider and models (ai_routing, app "kb-curation", projects keyed by these names).
AREAS = {"categorize": "Categorize sections", "personal": "Personal KB", "scope": "Scope check", "sn_ai": "ServiceNow",
         "sn_api": "ServiceNow", "verify": "Verify articles", "pipeline": "Article pipeline", "docgen": "Documents",
         "review": "Review", "main": "API", "assistant": "Personal KB", "gate": "Release check"}


def _caller() -> tuple[str, str]:
    """(area, function) of the first caller outside this module."""
    f = sys._getframe(1)
    while f is not None and f.f_globals.get("__name__") == __name__:
        f = f.f_back
    if f is None:
        return "unknown", "unknown"
    # a private helper (sn_ai._chat) is named after the function in the same module that called it
    while f.f_code.co_name.startswith("_") and f.f_back is not None and f.f_back.f_globals.get("__name__") == f.f_globals.get("__name__"):
        f = f.f_back
    return (f.f_globals.get("__name__") or "unknown").rsplit(".", 1)[-1], f.f_code.co_name


def _routed(area: str | None) -> dict | None:
    return ai_routing.choice("kb-curation", area, keys={"anthropic": bool(ANTHROPIC_API_KEY), "openai": bool(OPENAI_API_KEY)})


def provider(area: str | None = None) -> str:
    """The provider in use: the console's choice for this part if it made one, else the one asked for in .env if
    its key is there, otherwise whichever key is there, otherwise ""."""
    routed = _routed(area if area is not None else _caller()[0])
    if routed:
        return routed["provider"]
    want = AI_PROVIDER if AI_PROVIDER in ("anthropic", "openai") else "openai"
    keys = {"anthropic": ANTHROPIC_API_KEY, "openai": OPENAI_API_KEY}
    if keys[want]:
        return want
    other = "openai" if want == "anthropic" else "anthropic"
    return other if keys[other] else ""


def enabled() -> bool:
    return bool(provider())


def model(kind: str = "main", area: str | None = None) -> str:
    """The model that does this kind of job with the provider in use (the console's choice first)."""
    area = area if area is not None else _caller()[0]
    if kind == "atlas" and ATLAS_PROVIDER == "openai" and OPENAI_API_KEY:
        return ATLAS_OPENAI_MODEL                          # Atlas was put on OpenAI by itself (KB_ATLAS_PROVIDER)
    if kind == "atlas" and ATLAS_PROVIDER == "anthropic" and ANTHROPIC_API_KEY and ANTHROPIC_ATLAS_MODEL:
        return ANTHROPIC_ATLAS_MODEL
    routed = _routed(area)
    if kind == "atlas" and (routed["provider"] if routed else provider(area)) == "anthropic" and ANTHROPIC_ATLAS_MODEL:
        return ANTHROPIC_ATLAS_MODEL                       # Atlas has its own model, whatever Personal KB's chats use
    if routed:
        return routed["small"] if kind == "small" else routed["main"]
    if provider(area) == "anthropic":
        return {"small": ANTHROPIC_SMALL_MODEL, "personal": ANTHROPIC_PERSONAL_MODEL or ANTHROPIC_MODEL,
                "atlas": ANTHROPIC_PERSONAL_MODEL or ANTHROPIC_MODEL}.get(kind, ANTHROPIC_MODEL)
    return {"small": CATEGORIZE_MODEL, "personal": PERSONAL_MODEL, "atlas": PERSONAL_MODEL}.get(kind, SN_MODEL)


def off_message() -> str:
    return "AI is off: add ANTHROPIC_API_KEY or OPENAI_API_KEY to backend/.env."


_claude = None


def _anthropic_client():
    global _claude
    if _claude is None:
        import anthropic                                   # only needed when Claude is the provider

        _claude = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY, max_retries=2)
    return _claude


def _record(name: str, started: float, where: tuple[str, str], result=None, usage=None, error: BaseException | None = None) -> None:
    area, fn = where
    record_usage(app="kb-curation", project=area, project_name=AREAS.get(area), feature=fn, model=name, message=result,
                 usage=usage, ms=(time.monotonic() - started) * 1000, ok=error is None,
                 error=type(error).__name__ if error else None)


def record_embedding(model_name: str, usage, started: float) -> None:
    """One usage line for an embeddings request (always OpenAI), named after the part that asked."""
    try:
        area, fn = _caller()
        record_usage(app="kb-curation", project=area, project_name=AREAS.get(area), feature=fn, model=model_name,
                     usage=usage, ms=(time.monotonic() - started) * 1000, provider="openai", kind="embedding")
    except Exception:  # noqa: BLE001 - recording must never break indexing
        pass


def _ask_claude(name: str, system: str, messages: list[dict], max_tokens: int, timeout: int, want_json: bool,
                where: tuple[str, str] = ("unknown", "unknown")) -> str:
    import anthropic

    if want_json:
        system += "\n\nReply with the JSON object only: no code fence and no text before or after it."
    kw: dict = {"model": name, "system": system, "messages": messages, "timeout": timeout,
                # thinking counts toward max_tokens, so leave room for it on top of the answer
                "max_tokens": max_tokens + 8000}
    if name.startswith("claude-haiku"):
        kw["thinking"] = {"type": "disabled"}              # short sorting jobs: answer straight away
        kw["max_tokens"] = max_tokens
    else:
        kw["output_config"] = {"effort": ANTHROPIC_EFFORT}
    started = time.monotonic()
    try:
        try:
            if name.startswith(("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5")):
                # if a safety check declines the request, Anthropic re-runs it on a fallback model inside the same call
                r = _anthropic_client().beta.messages.create(**kw, betas=["server-side-fallback-2026-07-01"], fallbacks="default")
            else:
                r = _anthropic_client().messages.create(**kw)
        except Exception as e:
            _record(name, started, where, error=e)
            raise
        _record(name, started, where, result=r)
    except anthropic.RateLimitError as e:
        raise AIError("Claude is busy (rate limit).", retry=True) from e
    except anthropic.APIStatusError as e:
        raise AIError(f"Claude answered {e.status_code}: {e.message}", retry=e.status_code >= 500) from e
    except anthropic.APIConnectionError as e:
        raise AIError(f"Claude could not be reached ({type(e).__name__}).", retry=True) from e
    if r.stop_reason == "refusal":
        raise AIError("Claude declined to answer this one.")
    text = "".join(b.text for b in r.content if b.type == "text").strip()
    if r.stop_reason == "max_tokens":
        raise AIError("Claude's answer was cut off: it was longer than allowed.")
    return text


def _ask_openai(name: str, system: str, messages: list[dict], max_tokens: int, timeout: int, want_json: bool, temperature: float,
                where: tuple[str, str] = ("unknown", "unknown")) -> str:
    body: dict = {"model": name, "messages": [{"role": "system", "content": system}, *messages]}
    effort = ai_routing.openai_effort(name)
    if effort:           # GPT-5 and o-series: no temperature; the lightest thinking that still answers
        body["reasoning_effort"] = effort
    else:
        body["temperature"] = temperature
    if want_json:
        body["response_format"] = {"type": "json_object"}
    started = time.monotonic()
    try:
        try:
            r = httpx.post("https://api.openai.com/v1/chat/completions", timeout=timeout, headers={"Authorization": f"Bearer {OPENAI_API_KEY}"}, json=body)
        except Exception as e:
            _record(name, started, where, error=e)
            raise
        try:
            _record(name, started, where, usage=r.json().get("usage") if r.status_code == 200 else None,
                    error=None if r.status_code == 200 else RuntimeError(f"HTTP {r.status_code}"))
        except ValueError:
            pass
        if r.status_code in (429, 500, 502, 503, 504):
            raise AIError(f"OpenAI answered {r.status_code}.", retry=True)
        r.raise_for_status()
        return (r.json()["choices"][0]["message"]["content"] or "").strip()
    except httpx.HTTPStatusError as e:
        raise AIError(f"OpenAI answered {e.response.status_code}.") from e
    except httpx.HTTPError as e:
        raise AIError(f"OpenAI could not be reached ({type(e).__name__}).", retry=True) from e
    except (KeyError, IndexError, ValueError, AttributeError) as e:
        raise AIError(f"OpenAI's answer could not be read ({type(e).__name__}).", retry=True) from e


def ask(system: str, messages: list[dict], kind: str = "main", max_tokens: int = 8000, timeout: int = 180, want_json: bool = False,
        temperature: float = 0, area: str | None = None) -> str:
    """The AI's reply as text. `messages` are {"role": "user"|"assistant", "content": str}, oldest first, ending with the user's.
    `area` names the part of KB Curation asking when it is not the calling module (assistant.py asks as "personal")."""
    where = _caller()
    if area:
        where = (area, where[1])
    who = provider(where[0])
    if not who:
        raise AIError(off_message())
    msgs = [{"role": m["role"], "content": m["content"]} for m in messages if m.get("role") in ("user", "assistant") and (m.get("content") or "").strip()]
    while msgs and msgs[0]["role"] != "user":              # Claude wants the conversation to open with the user
        msgs.pop(0)
    name = model(kind, where[0])
    if ai_routing.provider_of(name) == "anthropic":
        return _ask_claude(name, system, msgs, max_tokens, timeout, want_json, where)
    return _ask_openai(name, system, msgs, max_tokens, timeout, want_json, temperature, where)


def parse_json(text: str) -> dict:
    """The JSON object in a reply, with or without a code fence or a sentence around it."""
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip(), flags=re.I)
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b < a:
        raise AIError("The AI's answer was not the JSON that was asked for.", retry=True)
    try:
        out = json.loads(s[a:b + 1])
    except json.JSONDecodeError as e:
        raise AIError("The AI's answer was not valid JSON.", retry=True) from e
    if not isinstance(out, dict):
        raise AIError("The AI's answer was not a JSON object.", retry=True)
    return out


def ask_json(system: str, user: str, kind: str = "main", max_tokens: int = 8000, timeout: int = 180, area: str | None = None) -> dict:
    return parse_json(ask(system, [{"role": "user", "content": user}], kind=kind, max_tokens=max_tokens, timeout=timeout, want_json=True,
                          area=area or _caller()[0]))
