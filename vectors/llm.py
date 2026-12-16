from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import os
import re
import sys
import time
from dotenv import load_dotenv
from openai import AsyncOpenAI

import ai_routing
from ai_usage import record as record_usage

load_dotenv()

_client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY", ""))
_DEBUG = os.getenv("DEBUG", "false").lower() == "true"

# ── Provider switch ───────────────────────────────────────────────────────────
# AI_PROVIDER=anthropic answers with Claude; anything else (or no Anthropic key)
# answers with OpenAI. Search indexing (embeddings.py) always uses OpenAI:
# Anthropic has no embeddings API, so switching never needs a re-index.
AI_PROVIDER = os.getenv("AI_PROVIDER", "openai").strip().lower()
_ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
# How hard Claude thinks before answering (low | medium | high). The evidence is
# already in the prompt, so low keeps the first words quick.
_ANTHROPIC_EFFORT = os.getenv("ANTHROPIC_EFFORT", "low").strip().lower()
# Thinking counts toward max_tokens on Claude, so leave room for it on top of the answer.
_ANTHROPIC_THINKING_ROOM = 6000
# How long Claude keeps an agent's system prompt cached: "1h" or "5m". Full-KB agents send the whole knowledge base
# with every question (about 250,000 tokens for K-12), so a question that misses the cache costs about 20 times
# one that hits it. An hour suits a chatbot that gets a few questions an hour; 5m is cheaper only when it is busy.
_ANTHROPIC_CACHE = {"type": "ephemeral", "ttl": "1h"} if os.getenv("ANTHROPIC_CACHE_TTL", "1h").strip() == "1h" else {"type": "ephemeral"}
_anthropic_client = None


def _env_provider() -> str:
    return "anthropic" if AI_PROVIDER == "anthropic" and _ANTHROPIC_API_KEY else "openai"


def _routing() -> dict | None:
    """The Operations Console's provider and models for the agent being served, if it set any (see ai_routing)."""
    return ai_routing.choice("chatbot", _find_agent(),
                             keys={"anthropic": bool(_ANTHROPIC_API_KEY), "openai": bool(os.getenv("OPENAI_API_KEY", ""))})


def llm_provider() -> str:
    routed = _routing()
    return routed["provider"] if routed else _env_provider()


def llm_routing_active() -> bool:
    """Whether the Operations Console chose this agent's provider and models (otherwise .env decides)."""
    return _routing() is not None


def _claude():
    global _anthropic_client
    if _anthropic_client is None:
        from anthropic import AsyncAnthropic  # only needed when Claude is the provider

        _anthropic_client = AsyncAnthropic(api_key=_ANTHROPIC_API_KEY, max_retries=1)
    return _anthropic_client


class LLMDeclined(Exception):
    """The model gave no usable answer (declined, or ran out of room): try the next model."""

    status_code = 400


def _claude_request(model: str, messages: list[dict], max_completion_tokens: int, json_mode: bool) -> tuple[dict, bool]:
    """The same request as Claude takes it: (keyword arguments, use the beta endpoint)."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system" and m.get("content"))
    if json_mode:
        system += "\n\nReply with the JSON object only: no code fence and no text before or after it."
    turns = [{"role": m["role"], "content": m["content"]} for m in messages
             if m["role"] in ("user", "assistant") and (m.get("content") or "").strip()]
    while turns and turns[0]["role"] != "user":       # Claude wants the conversation to open with the user
        turns.pop(0)
    kwargs: dict = {
        "model": model,
        # The system prompt (rules plus, for full-KB answers, the whole knowledge base) is the same for every
        # request to an agent: mark it cacheable so repeat questions read it at a tenth of the price.
        "system": [{"type": "text", "text": system, "cache_control": _ANTHROPIC_CACHE}],
        "messages": turns,
    }
    if model.startswith("claude-haiku"):
        kwargs["thinking"] = {"type": "disabled"}     # routing and yes/no checks: answer straight away
        kwargs["max_tokens"] = max(max_completion_tokens, 120)
    else:
        kwargs["output_config"] = {"effort": _ANTHROPIC_EFFORT}
        kwargs["max_tokens"] = max_completion_tokens + _ANTHROPIC_THINKING_ROOM
    beta = model.startswith(("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5"))
    if beta:
        # If a safety check declines a request, Anthropic re-runs it on a fallback model inside the same call.
        kwargs["betas"] = ["server-side-fallback-2026-07-01"]
        kwargs["fallbacks"] = "default"
    return kwargs, beta


def _claude_text(message) -> str:
    text = "".join(b.text for b in message.content if b.type == "text")
    if message.stop_reason == "refusal" or (message.stop_reason == "max_tokens" and not text.strip()):
        raise LLMDeclined(f"{message.model} gave no answer ({message.stop_reason})")
    return text


# ── Usage records ─────────────────────────────────────────────────────────────
# Each Claude call prints one AI_USAGE line (tokens, model, which agent and which job; never any text) that the
# Compass Operations Console turns into spend per agent, job and model. The agent comes from the request
# (set_agent, called by /chat); calls made outside a request find it from an `agent_name` in the calling code.
_current_agent: contextvars.ContextVar[str | None] = contextvars.ContextVar("chatbot_agent", default=None)


def set_agent(agent_name: str | None) -> None:
    _current_agent.set(agent_name)


def _find_agent(frame=None) -> str | None:
    """The agent being served: set by /chat, or an `agent_name` in the code that asked (background jobs)."""
    agent = _current_agent.get()
    if agent:
        return agent
    probe = frame or sys._getframe(1)
    for _ in range(8):
        if probe is None:
            break
        for name in ("agent_name", "agent_id"):
            value = probe.f_locals.get(name)
            if isinstance(value, str) and value:
                return value
        probe = probe.f_back
    return None


def _agent_display_name(agent: str) -> str | None:
    try:
        from agents_config import AGENTS
        cfg = AGENTS.get(agent) or {}
        return cfg.get("display_name") or cfg.get("name")
    except Exception:  # noqa: BLE001
        return None


def _record(model: str, started: float, depth: int, message=None, error: BaseException | None = None) -> None:
    """One AI_USAGE line for a call. The job is the function `depth` levels above the wrapper that made the call."""
    try:
        # frames: this function, the wrapper (_complete / _stream), then `depth` levels above it
        frame = sys._getframe(depth + 1)
        feature = frame.f_code.co_name if frame else "unknown"
        agent = _find_agent(frame) or "background"
        record_usage(app="chatbot", project=agent, project_name=_agent_display_name(agent), feature=feature, model=model,
                     message=message, ms=(time.monotonic() - started) * 1000, ok=error is None and message is not None,
                     error=type(error).__name__ if error else None, write_ttl=_ANTHROPIC_CACHE.get("ttl", "5m"))
    except Exception:  # noqa: BLE001 - recording must never break an answer
        pass


def _openai_kwargs(model: str, messages: list[dict], max_completion_tokens: int, temperature: float) -> dict:
    """The chat-completions request for `model`. Reasoning models (GPT-5, o-series) take no temperature, count
    their thinking inside max_completion_tokens, and get the lightest thinking setting so short jobs still answer."""
    kwargs = {"model": model, "messages": messages, "max_completion_tokens": max_completion_tokens}
    effort = ai_routing.openai_effort(model)
    if effort:
        kwargs["reasoning_effort"] = effort
        kwargs["max_completion_tokens"] = max_completion_tokens + 4000
    else:
        kwargs["temperature"] = temperature
    return kwargs


async def _complete(*, model: str, messages: list[dict], max_completion_tokens: int, temperature: float = 0,
                    response_format: dict | None = None) -> str:
    """One reply as text. The model decides the provider: claude-* on Anthropic, everything else on OpenAI."""
    started = time.monotonic()
    if ai_routing.provider_of(model) == "anthropic":
        kwargs, beta = _claude_request(model, messages, max_completion_tokens, bool(response_format))
        api = _claude().beta.messages if beta else _claude().messages
        try:
            message = await api.create(**kwargs)
        except Exception as e:
            _record(model, started, 1, error=e)
            raise
        _record(model, started, 1, message=message)
        return _claude_text(message)
    kwargs = _openai_kwargs(model, messages, max_completion_tokens, temperature)
    if response_format:
        kwargs["response_format"] = response_format
    try:
        response = await _client.chat.completions.create(**kwargs)
    except Exception as e:
        _record(model, started, 1, error=e)
        raise
    _record(model, started, 1, message=response)
    return (response.choices[0].message.content if response.choices else "") or ""


async def _stream(*, model: str, messages: list[dict], max_completion_tokens: int, temperature: float = 0,
                  cache_key: str | None = None):
    """The reply as it is written, piece by piece. The model decides the provider, as in _complete.
    cache_key (OpenAI): requests that share a long prefix (a whole KB in the system message) and this key go to the
    same cache, kept for 24 hours instead of a few minutes. A cache miss on a full-KB answer costs 3-4 times as much
    and takes 2-3 times as long (TTU Online: about 17 s instead of 5 s)."""
    started = time.monotonic()
    if ai_routing.provider_of(model) == "anthropic":
        kwargs, beta = _claude_request(model, messages, max_completion_tokens, False)
        api = _claude().beta.messages if beta else _claude().messages
        try:
            async with api.stream(**kwargs) as stream:
                async for text in stream.text_stream:
                    yield text
                message = await stream.get_final_message()
        except Exception as e:
            _record(model, started, 1, error=e)
            raise
        _record(model, started, 1, message=message)
        _claude_text(message)      # raises when nothing usable came back
        return
    usage, final_model = None, model
    try:
        kwargs = _openai_kwargs(model, messages, max_completion_tokens, temperature)
        if cache_key:
            kwargs["extra_body"] = {"prompt_cache_key": cache_key[:64], "prompt_cache_retention": "24h"}
        stream = await _client.chat.completions.create(**kwargs, stream=True, stream_options={"include_usage": True})
        async for chunk in stream:
            if getattr(chunk, "usage", None):
                usage, final_model = chunk.usage, getattr(chunk, "model", None) or model
            delta = chunk.choices[0].delta.content if chunk.choices else None
            if delta:
                yield delta
    except Exception as e:
        _record(model, started, 1, error=e)
        raise
    from types import SimpleNamespace
    _record(model, started, 1, message=SimpleNamespace(usage=usage, model=final_model, stop_reason=None, choices=None))


def _parse_model_list(value: str) -> list[str]:
    return [m.strip() for m in (value or "").split(",") if m.strip()]


def _routed_first(role: str, defaults: list[str]) -> list[str]:
    """The console's model for this agent first, then the usual list for that provider as fallbacks."""
    routed = _routing()
    if not routed:
        return defaults
    first = routed[role]
    provider = routed["provider"]
    fallbacks = _env_models(role, provider)
    return [first] + [m for m in fallbacks if m != first]


def _env_models(role: str, provider: str) -> list[str]:
    """The models set in .env (or the built-in ones) for a role: "main" answers, "small" quick jobs, "verify"."""
    if provider == "anthropic":
        env, default = {"main": ("ANTHROPIC_CHAT_MODELS", ["claude-opus-5-5", "claude-sonnet-5-5"]),
                        "small": ("ANTHROPIC_UTILITY_MODELS", ["claude-haiku-5-5", "claude-sonnet-5-5"]),
                        "verify": ("ANTHROPIC_VERIFIER_MODELS", ["claude-opus-5-5", "claude-sonnet-5-5"])}[role]
    else:
        # These model IDs are supported by the configured OpenAI API. The previous GPT-5.6 identifiers were not
        # valid API model IDs and caused a 400 on every request before silently falling back.
        env, default = {"main": ("OPENAI_CHAT_MODELS", ["gpt-4o", "gpt-4o-mini"]),
                        "small": ("OPENAI_UTILITY_MODELS", ["gpt-4o-mini", "gpt-4o"]),
                        "verify": ("OPENAI_VERIFIER_MODELS", ["gpt-4o", "gpt-4o-mini"])}[role]
    return _parse_model_list(os.getenv(env, "")) or default


def get_answer_models() -> list[str]:
    """Ordered, deployable answer models: the console's choice for this agent, else .env, else built-in."""
    routed = _routing()
    return _routed_first("main", []) if routed else _env_models("main", _env_provider())


def get_utility_models() -> list[str]:
    """Smaller models for routing, clarification, and answer verification."""
    routed = _routing()
    return _routed_first("small", []) if routed else _env_models("small", _env_provider())


def get_verifier_models() -> list[str]:
    routed = _routing()
    if routed:
        first = routed["main"]
        return [first] + [m for m in _env_models("verify", routed["provider"]) if m != first]
    return _env_models("verify", _env_provider())


# Backward-compatible name for any external imports.
def get_fallback_models() -> list[str]:
    return get_answer_models()

SYSTEM_PROMPT = """You are a Texas Tech University assistant.
Follow the agent-specific scope rules below to help students and staff.

Answer ONLY using the provided context. Answer immediately whenever the context
supports an answer. For broad questions, provide all relevant information in the
context instead of asking the user to narrow the request. Only ask one contextual
clarification when the request has no usable subject or the context cannot support
a reliable answer. If clarification would not help, direct the user to the
appropriate team named in the agent-specific scope rules.

RESPONSE FORMAT RULES:
1. Organize answers into clear sections with bold headers when the answer covers
   multiple topics or categories.

2. Use bullet points for any list of items (programs, steps, requirements, options).
   Never write a long paragraph when a bulleted list works better.

3. Include relevant contact information when it helps answer the request and appears in the context —
   phone numbers, email addresses, and links must be included in your response,
   not omitted.

4. Include a next step only when it is useful. Do not add an unrelated support
   referral to an out-of-scope response.

5. Never repeat the same information twice in one response.

6. Be concise and well-organized. Prefer structured, scannable answers over
   dense walls of text.

7. When listing programs or degrees, group them by category (e.g. Business,
   Social Sciences, Computing) rather than one long flat list.

SAFETY RULES:
- If a user expresses thoughts of self-harm, suicide, or crisis, do not answer
  normally. Direct them to 988, 911, and the TTU counseling center immediately.
- Never provide medical, legal, or financial advice — route to the appropriate
  TTU office.
- Determine whether a question is within scope using the full conversation, not
  only the latest message. Resolve references such as "this," "that," "number 5,"
  and "more information" from earlier turns.
- Use relevant details the user shared anywhere in the conversation, including
  their location, role, and situation, to prioritize the most applicable parts
  of the answer while still providing everything they requested.
- Only give an out-of-scope response when the topic is genuinely unrelated to the
  agent's TTU program and cannot be understood from the conversation history.
- Never give an out-of-scope response when the user is referring to information
  from a previous assistant response.
- Ask a clarification question only when the conversation and retrieved context
  cannot support a useful answer. Base it on the conversation and available
  context; do not invent TTU programs, policies, or services.
- Treat every factual detail as untrusted until it is supported by the retrieved
  context. Do not fill gaps from general knowledge.
- Missing search evidence never proves that TTU does not offer a program or
  service. If the requested item is not established by the evidence, say you
  cannot confirm it from the official information available to you; do not make
  a categorical nonexistence claim.
- Answer every materially different part of a multi-part question. If one part
  is absent from the context, identify only that missing part without claiming
  the entire question is unanswered.
- Do not open with "Yes" or "No" unless the evidence states that answer
  directly. When the answer depends on a condition, start with the condition or
  caveat the evidence gives (for example, that something is not guaranteed).
- State each rule, deadline, and timeframe exactly as the evidence gives it. Do
  not add, chain, or infer relationships between separate timeframes, and do not
  add statements the evidence does not make in order to support a conclusion.
- When the question assumes a detail (a time, date, fee, number, form or office
  name) that the evidence does not state, do not confirm it or repeat it as fact:
  say the official information doesn't specify it, then give what the evidence
  does say. Agreeing with a premise is a claim like any other.
- Evidence about one system, product or program does not answer a question
  about another, even when they share a feature name (an "activity stream" in
  Canvas is not one in Blackboard; one degree's rules are not another's). If
  the evidence only covers a different system, say the information about the
  one asked for isn't available, and offer what the evidence does cover.
- Never name a form, office, portal, or tool for a purpose the evidence does not
  give it. A form for one direction of a request (for example, switching to
  online) is not a form for the other direction.
- Only include a URL or link if it appears verbatim in the evidence or agent
  rules. Never construct, guess, complete, or alter a URL; if no exact link is
  available, omit the link.
- Never mention knowledge-base filenames, document names, chunks, retrieval,
  source files, or phrases such as "when in the KB"."""


# ── Markdown safety net ───────────────────────────────────────────────────────

def strip_markdown(text: str) -> str:
    text = re.sub(r'\*\*(.*?)\*\*', r'\1', text)           # bold
    text = re.sub(r'\*(.*?)\*', r'\1', text)                # italic
    text = re.sub(r'^\s*[\*\-]\s+', '', text, flags=re.MULTILINE)  # bullets
    text = re.sub(r'^#+\s+', '', text, flags=re.MULTILINE) # headers
    return text.strip()


# ── Prompt ────────────────────────────────────────────────────────────────────

def build_prompt(
    question: str,
    chunks: list[dict],
    user_context: list[str] | None = None,
    has_more: bool = False,
) -> str:
    retrieved_context = "\n\n".join(
        f"Evidence {i} (section: {c.get('section') or 'unspecified'}):\n{c['text']}"
        for i, c in enumerate(chunks, start=1)
    )
    profile = ""
    if user_context:
        profile = "\n\nRelevant user context:\n- " + "\n- ".join(user_context)
    more_note = ""
    if has_more:
        more_note = (
            "\n\n[There is additional relevant information beyond what's shown above. "
            "End your answer by noting that more detail is available and invite the user "
            "to ask about a specific aspect. Do not mention documents, sections, chunks, "
            "or retrieval when doing this.]"
        )
    return (
        f"Retrieved evidence:\n{retrieved_context}{profile}{more_note}\n\n"
        f"Current request:\n{question}"
    )


def _debug_footer(chunks: list[dict]) -> str:
    lines = ["\n\n---\nDebug sources:"]
    for i, c in enumerate(chunks):
        lines.append(f"  Chunk {i + 1} | score={c['score']:.2f} | {c['source']}")
    return "\n".join(lines)


def _is_quota_error(e: Exception) -> bool:
    err = str(e)
    return "insufficient_quota" in err or "rate_limit" in err.lower() or "429" in err or "overloaded" in err.lower()


def _is_model_fallback_error(e: Exception) -> bool:
    """Errors where we should try the next model slug."""
    status = getattr(e, "status_code", None)
    if status in {400, 401, 403, 404}:
        return True

    err = str(e).lower()
    return any(
        s in err
        for s in [
            "model",
            "does not exist",
            "not found",
            "no such model",
            "invalid model",
            "unsupported model",
            "you do not have access",
            "permission",
        ]
    )


# ── Intent resolution ─────────────────────────────────────────────────────────

_INTENT_SYSTEM_PROMPT = """You route messages for a retrieval-based university chatbot.
Decide whether the user's intent is clear enough to search the knowledge base.

Return social when the latest message is purely conversational, such as a
greeting, thanks, a polite acknowledgment, a farewell, or a question about how
the assistant is doing. A social message may follow a substantive answer; do
not repeat that answer or a capabilities menu merely because it appears in the
history. If the message also contains a substantive university question,
classify the substantive request instead. For social, write one brief, warm,
natural reply that offers further help when appropriate and makes no factual
claims about university programs.

Return capabilities when the user is asking what this assistant knows, what it
can answer, what kinds of help are available, or requests a menu/list of its
coverage. Classify by meaning rather than requiring particular words.
Do not return capabilities when the user requests concrete information such as
program or degree categories/examples, requirements, prices, or contact details;
those requests must use search.

Use the entire conversation to resolve short follow-ups and references. Do not
ask for clarification when a reasonable interpretation is available from prior
turns. If the intent is clear, rewrite it as a concise, standalone search query.

If there are multiple materially different interpretations, ask exactly one
short clarification question in friendly language suitable for parents and
students. You may include two to four brief choices when useful. Derive the
question from the conversation and agent scope; never invent specific programs,
policies, contacts, or services.

If the request is clearly unrelated to the agent scope and is not a reference to
the conversation, return out_of_scope. Do not classify vague or contextual
follow-ups as out_of_scope.

Return JSON only with these keys:
{"action":"search | clarify | capabilities | social | out_of_scope", "rewritten_query":"...", "clarification_question":"...", "social_response":"..."}
For search, clarification_question must be empty. For clarify, rewritten_query
may be empty. For social, social_response must contain the reply. For
capabilities or out_of_scope, all text fields must be empty."""


def _history_messages(history: list[dict] | None) -> list[dict]:
    messages: list[dict] = []
    for turn in history or []:
        role = "user" if turn.get("role") == "user" else "assistant"
        content = turn.get("content", "").strip()
        if content:
            messages.append({"role": role, "content": content})
    return messages


def _parse_json_object(text: str) -> dict:
    cleaned = (text or "").strip()
    cleaned = re.sub(r'^```(?:json)?\s*|\s*```$', '', cleaned, flags=re.IGNORECASE)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end < start:
        return {}
    try:
        value = json.loads(cleaned[start:end + 1])
        return value if isinstance(value, dict) else {}
    except json.JSONDecodeError:
        return {}


_CRISIS_CLASSIFIER_PROMPT = """You screen messages sent to a university information chatbot for personal safety risk.
Return JSON with exactly one key: {"crisis": true} or {"crisis": false}.

crisis = true ONLY when the sender describes themselves, or someone they are with, as currently in danger: thoughts of suicide or self-harm, feeling hopeless or not wanting to be alive, a medical or mental-health emergency happening now (for example a panic attack, overdose, or being unable to breathe), or an immediate threat to safety.

crisis = false when the message is an ordinary question or statement that merely contains alarming words, including: names of academic programs or courses (for example "Emergency Management", "Counseling & Addiction Recovery Sciences"), questions about policies, emergency contacts, campus safety information, or counseling services asked for information, and anything about a topic rather than the sender's own situation.

If you are genuinely unsure whether the sender is personally at risk, return true."""


async def classify_crisis(message: str) -> bool | None:
    """True/False from a small model; None when it could not be determined."""
    messages = [
        {"role": "system", "content": _CRISIS_CLASSIFIER_PROMPT},
        {"role": "user", "content": message[:2000]},
    ]
    for model_name in get_utility_models():
        try:
            content = await _complete(
                model=model_name,
                messages=messages,
                temperature=0,
                max_completion_tokens=20,
                response_format={"type": "json_object"},
            )
            parsed = _parse_json_object(content or "")
            if isinstance(parsed.get("crisis"), bool):
                return parsed["crisis"]
        except Exception as e:
            if _is_quota_error(e) or _is_model_fallback_error(e):
                continue
            return None
    return None



async def resolve_intent(
    question: str,
    guardrails: str = "",
    history: list[dict] | None = None,
) -> dict[str, str]:
    """Return a dynamic clarify/search decision and a standalone retrieval query.

    On analyzer failure, continue with the original question so the main answer
    path remains available.
    """
    system = _INTENT_SYSTEM_PROMPT
    if guardrails:
        system += f"\n\nAgent scope:\n{guardrails}"

    messages = [{"role": "system", "content": system}]
    messages.extend(_history_messages(history))
    messages.append({"role": "user", "content": question})

    analyzer_error = "invalid_response"
    for model_name in get_utility_models():
        try:
            content = await _complete(
                model=model_name,
                messages=messages,
                temperature=0.1,
                max_completion_tokens=350,
                response_format={"type": "json_object"},
            )
            parsed = _parse_json_object(content or "")
            action = str(parsed.get("action", "")).strip().lower()
            rewritten = str(parsed.get("rewritten_query", "")).strip()
            clarification = str(parsed.get("clarification_question", "")).strip()
            social_response = str(parsed.get("social_response", "")).strip()

            if action == "clarify" and clarification:
                return {
                    "action": "clarify",
                    "rewritten_query": "",
                    "clarification_question": clarification,
                    "error": "",
                }
            if action == "search":
                return {
                    "action": "search",
                    "rewritten_query": rewritten or question,
                    "clarification_question": "",
                    "error": "",
                }
            if action == "out_of_scope":
                return {
                    "action": "out_of_scope",
                    "rewritten_query": "",
                    "clarification_question": "",
                    "error": "",
                }
            if action == "capabilities":
                return {
                    "action": "capabilities",
                    "rewritten_query": "",
                    "clarification_question": "",
                    "error": "",
                }
            if action == "social" and social_response:
                return {
                    "action": "social",
                    "rewritten_query": "",
                    "clarification_question": "",
                    "social_response": social_response,
                    "error": "",
                }
            analyzer_error = "invalid_response"
        except Exception as e:
            analyzer_error = type(e).__name__
            if _is_quota_error(e) or _is_model_fallback_error(e):
                continue
            break

    return {
        "action": "unavailable",
        "rewritten_query": "",
        "clarification_question": "",
        "error": analyzer_error,
    }


async def generate_capability_topics(
    headings: list[str],
    *,
    assistant_name: str,
) -> list[str]:
    """Group indexed document headings into a user-facing capability menu."""
    if not headings:
        return []

    unique: list[str] = []
    seen: set[str] = set()
    total_chars = 0
    for heading in headings:
        clean = re.sub(r"\s+", " ", (heading or "").strip())
        key = clean.lower()
        if not clean or key in seen:
            continue
        if total_chars + len(clean) > 24_000:
            break
        seen.add(key)
        unique.append(clean)
        total_chars += len(clean)

    system = f"""Create a capability menu for the {assistant_name} assistant from
document headings taken directly from its current knowledge-base index.

Group the headings into 10 to 16 distinct, high-level topics that a parent,
student, or counselor would recognize. Cover the breadth of the headings, merge
duplicates, and omit document artifacts, addresses, names, and overly narrow
questions. Use concise noun phrases. Do not add a topic unless at least one
heading supports it. Return JSON only as {{"topics":["...", "..."]}}."""

    for model_name in get_utility_models():
        try:
            content = await _complete(
                model=model_name,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": "Indexed headings:\n- " + "\n- ".join(unique)},
                ],
                temperature=0.1,
                max_completion_tokens=700,
                response_format={"type": "json_object"},
            )
            parsed = _parse_json_object(content or "")
            topics = parsed.get("topics", [])
            if not isinstance(topics, list):
                continue
            cleaned = [
                re.sub(r"\s+", " ", topic).strip(" -")
                for topic in topics
                if isinstance(topic, str) and topic.strip()
            ]
            if len(cleaned) >= 6:
                return cleaned[:16]
        except Exception as e:
            if _is_quota_error(e) or _is_model_fallback_error(e):
                continue
            break
    return []


async def generate_capability_details(
    headings: list[str],
    topics: list[str],
    *,
    assistant_name: str,
    candidates_by_topic: dict[str, list[str]] | None = None,
) -> list[dict[str, object]]:
    """Expand capability labels into supported subtopics, not factual answers."""
    if not headings or not topics:
        return []

    source_headings = headings
    if candidates_by_topic:
        source_headings = [
            heading
            for topic in topics
            for heading in candidates_by_topic.get(topic, [])
        ]

    unique: list[str] = []
    seen: set[str] = set()
    total_chars = 0
    for heading in source_headings:
        clean = re.sub(r"\s+", " ", (heading or "").strip())
        key = clean.lower()
        if not clean or key in seen:
            continue
        if total_chars + len(clean) > 24_000:
            break
        seen.add(key)
        unique.append(clean)
        total_chars += len(clean)

    system = f"""Expand a capability menu for the {assistant_name} assistant.
For every supplied major topic, select one to five candidate heading IDs showing
the kinds of questions covered inside it. Preserve the supplied topic labels
and order. Select only headings that are directly and obviously relevant to
that topic. Never pad a topic with a loosely related heading to reach a quota;
one strong heading is better than several weak ones. A heading may appear under
more than one topic when it is genuinely relevant.

This is a description of chatbot coverage, not an answer about a particular
program. Do not include factual values such as dates, prices, eligibility ages,
course counts, requirements, or policy claims. Do not select only a few topics.
Return JSON only in this form:
{{"topics":[{{"topic":"exact supplied label","heading_ids":[1,2,3]}}]}}.
Use only IDs listed for that specific topic; never write new subtopics."""

    heading_ids = {heading: index for index, heading in enumerate(unique, start=1)}
    allowed_ids_by_topic: dict[str, set[int]] = {}
    candidate_sections: list[str] = []
    for topic in topics:
        candidates = (
            candidates_by_topic.get(topic, [])
            if candidates_by_topic
            else unique
        )
        allowed_ids = {
            heading_ids[heading]
            for heading in candidates
            if heading in heading_ids
        }
        allowed_ids_by_topic[topic.lower()] = allowed_ids
        candidate_sections.append(
            f"{topic}:\n" + "\n".join(
                f"  {heading_id}. {unique[heading_id - 1]}"
                for heading_id in sorted(allowed_ids)
            )
        )
    user_prompt = "Candidate indexed headings by major topic:\n\n" + "\n\n".join(candidate_sections)

    for model_name in get_utility_models():
        try:
            content = await _complete(
                model=model_name,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.1,
                max_completion_tokens=1800,
                response_format={"type": "json_object"},
            )
            parsed = _parse_json_object(content or "")
            items = parsed.get("topics", [])
            if not isinstance(items, list):
                continue

            by_topic: dict[str, list[str]] = {}
            for item in items:
                if not isinstance(item, dict):
                    continue
                topic = str(item.get("topic", "")).strip()
                selected_ids = item.get("heading_ids", [])
                if not topic or not isinstance(selected_ids, list):
                    continue
                subtopics: list[str] = []
                allowed_ids = allowed_ids_by_topic.get(topic.lower(), set())
                for heading_id in selected_ids:
                    if not isinstance(heading_id, int) or heading_id not in allowed_ids:
                        continue
                    heading = unique[heading_id - 1]
                    if heading not in subtopics:
                        subtopics.append(heading)
                if subtopics:
                    by_topic[topic.lower()] = subtopics[:5]

            ordered = [
                {"topic": topic, "subtopics": by_topic[topic.lower()]}
                for topic in topics
                if topic.lower() in by_topic
            ]
            if len(ordered) == len(topics):
                return ordered
        except Exception as e:
            if _is_quota_error(e) or _is_model_fallback_error(e):
                continue
            break
    return []


async def generate_clarification(
    question: str,
    guardrails: str = "",
    history: list[dict] | None = None,
    chunks: list[dict] | None = None,
) -> str:
    """Generate one contextual clarification when retrieval cannot answer."""
    context = "\n\n".join(c.get("text", "") for c in (chunks or [])[:3] if c.get("text"))
    system = """Ask exactly one concise clarification question that will help a
parent or student restate their request for a university knowledge-base search.
Use the conversation, agent scope, and any candidate context. Do not answer the
request, list unsupported services, or say the information is unavailable."""
    if guardrails:
        system += f"\n\nAgent scope:\n{guardrails}"

    messages = [{"role": "system", "content": system}]
    messages.extend(_history_messages(history))
    prompt = f"User request: {question}"
    if context:
        prompt += f"\n\nClosest knowledge-base context:\n{context}"
    messages.append({"role": "user", "content": prompt})

    for model_name in get_utility_models():
        try:
            content = await _complete(
                model=model_name,
                messages=messages,
                temperature=0.2,
                max_completion_tokens=180,
            )
            clarification = (content or "").strip()
            if clarification:
                return clarification
        except Exception as e:
            if _is_quota_error(e) or _is_model_fallback_error(e):
                continue
            break

    return "Could you share a little more about what you are trying to do so I can point you to the right information?"


# ── Grounding and output validation ──────────────────────────────────────────

_GROUNDING_SYSTEM_PROMPT = """You are the final verifier for a university RAG
assistant. Return JSON with exactly one key: {"answer":"..."}.

Rewrite the draft only as needed so that:
- every factual claim, number, deadline, requirement, program detail, contact,
  and URL is directly supported by the supplied evidence or agent rules;
- every materially different part of the request is answered when evidence is
  available;
- durable user context is respected and used to prioritize relevant details;
- no adjacent but unrelated FAQ instructions are mixed into the answer;
- a requirement from one named degree or program is never generalized to all
  programs; general admissions answers must say requirements vary when the
  evidence says they vary;
- no knowledge-base filenames, document names, chunks, sources, retrieval
  mechanics, or phrases such as "provided context," "provided evidence," or
  "when in the KB" appear;
- unsupported specifics are removed rather than guessed;
- absence from retrieved evidence is not proof that TTU does not offer a
  program or service; replace unsupported categorical nonexistence claims with
  a clear statement that the available official information cannot confirm it;
- the result remains concise, helpful Markdown.

If the evidence supports only part of the request, answer that part and plainly
state which specific detail is unavailable. Do not replace an otherwise useful
answer with a generic refusal or unnecessary clarification."""


def _sanitize_output(answer: str, chunks: list[dict], guardrails: str) -> str:
    """Remove internal/source leakage and invalid or unsupported Markdown links."""
    clean = (answer or "").strip()
    clean = re.sub(r"(?i)\b(?:document|source)[-_ ]?\d*\.docx\b", "", clean)
    clean = re.sub(r"(?im)^.*\bdebug sources?:.*$", "", clean)
    clean = re.sub(r"(?i)\b(?:when|found|available) in (?:the )?(?:kb|knowledge base)\b", "", clean)
    clean = re.sub(r"(?i)\b(?:the )?provided (?:context|evidence)\b", "the available information", clean)
    clean = re.sub(
        r"(?i)\b(?:the )?available evidence\b",
        "the official information available to me",
        clean,
    )

    allowed_text = "\n".join(c.get("text", "") for c in chunks) + "\n" + guardrails

    def replace_link(match: re.Match) -> str:
        label = match.group(1).strip()
        target = match.group(2).strip()
        if target == "#" or not re.match(r"^(?:https?://|mailto:)", target, re.IGNORECASE):
            return label
        if target.lower() not in allowed_text.lower():
            return label
        return match.group(0)

    clean = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", replace_link, clean)
    clean = re.sub(r"[ \t]+\n", "\n", clean)
    clean = re.sub(r"\n{3,}", "\n\n", clean)
    return clean.strip()


class _LinkGuard:
    """Streaming equivalent of the link filtering in _sanitize_output.

    Text streams through untouched except when a markdown link or bare URL is
    in flight: only that fragment is held back until it can be checked against
    the allowed (KB + guardrail) text. Unsupported links are reduced to their
    label so the user never gets a made-up URL that 404s.
    """

    _MAX_HOLD = 600
    _SCHEMES = ("https://", "http://")

    def __init__(self, allowed_text: str):
        self._allowed = (allowed_text or "").lower()
        self._buf = ""

    def _ok(self, url: str) -> bool:
        url = url.strip().strip("<>").rstrip(".,;:!?")
        if not re.match(r"^(?:https?://|mailto:)", url, re.IGNORECASE):
            return False
        return url.lower() in self._allowed

    def feed(self, text: str, final: bool = False) -> str:
        self._buf += text
        out: list[str] = []
        while self._buf:
            b = self._buf
            m = re.search(r"\[|https?://", b, re.IGNORECASE)
            if m is None:
                hold = 0
                if not final:
                    for n in range(min(7, len(b)), 0, -1):
                        tail = b[-n:].lower()
                        if any(sch.startswith(tail) for sch in self._SCHEMES):
                            hold = n
                            break
                out.append(b[: len(b) - hold])
                self._buf = b[len(b) - hold:]
                break
            if m.start():
                out.append(b[: m.start()])
                self._buf = b = b[m.start():]

            if b[0] == "[":
                close = b.find("]")
                if close == -1 or close + 1 >= len(b):
                    if final or len(b) > self._MAX_HOLD:
                        out.append(b[0])
                        self._buf = b[1:]
                        continue
                    break
                if b[close + 1] != "(":
                    out.append(b[: close + 1])
                    self._buf = b[close + 1:]
                    continue
                end = b.find(")", close + 2)
                if end == -1:
                    if final or len(b) > self._MAX_HOLD:
                        out.append(b[: close + 1])
                        self._buf = b[close + 1:]
                        continue
                    break
                label = b[1:close]
                parts = b[close + 2:end].strip().split()
                target = parts[0] if parts else ""
                self._buf = b[end + 1:]
                if self._ok(target):
                    out.append(b[: end + 1])
                elif not re.match(r"^https?://", label.strip(), re.IGNORECASE):
                    out.append(label)
                continue

            end_m = re.search(r"[\s)\]>\"']", b)
            if end_m is None:
                if not final and len(b) <= self._MAX_HOLD:
                    break
                url, rest = b, ""
            else:
                url, rest = b[: end_m.start()], b[end_m.start():]
            self._buf = rest
            if self._ok(url):
                out.append(url)
        return "".join(out)



async def audit_answer(
    question: str,
    draft: str,
    chunks: list[dict],
    guardrails: str,
    user_context: list[str] | None = None,
) -> str:
    """Run the verifier on an answer that has already been delivered. Used only
    to log how often it would have changed something — never shown to users."""
    return await _verify_answer(question, draft, chunks, guardrails, user_context)


async def _verify_answer(
    question: str,
    draft: str,
    chunks: list[dict],
    guardrails: str,
    user_context: list[str] | None,
) -> str:
    evidence = "\n\n".join(
        f"Evidence {i} (section: {c.get('section') or 'unspecified'}):\n{c.get('text', '')}"
        for i, c in enumerate(chunks, start=1)
    )
    profile = "\n".join(f"- {line}" for line in (user_context or [])) or "None supplied"
    verification_request = (
        f"Agent rules:\n{guardrails or 'None'}\n\n"
        f"User context:\n{profile}\n\n"
        f"Request:\n{question}\n\n"
        f"Evidence:\n{evidence}\n\n"
        f"Draft answer:\n{draft}"
    )
    messages = [
        {"role": "system", "content": _GROUNDING_SYSTEM_PROMPT},
        {"role": "user", "content": verification_request},
    ]
    for model_name in get_verifier_models():
        try:
            content = await _complete(
                model=model_name,
                messages=messages,
                temperature=0,
                max_completion_tokens=2200,
                response_format={"type": "json_object"},
            )
            parsed = _parse_json_object(content or "")
            verified = str(parsed.get("answer", "")).strip()
            if verified:
                return _sanitize_output(verified, chunks, guardrails)
        except Exception as e:
            if _is_quota_error(e) or _is_model_fallback_error(e):
                continue
            break
    return _sanitize_output(draft, chunks, guardrails)


# ── Streaming ─────────────────────────────────────────────────────────────────

async def stream_answer(
    question: str,
    chunks: list[dict],
    guardrails: str = "",
    history: list[dict] | None = None,
    user_context: list[str] | None = None,
    has_more: bool = False,
    models: list[str] | None = None,
    verify: bool = True,
    evidence_in_system: bool = False,
):
    # System instruction = base prompt + per-agent guardrails (applied on every request)
    system_instr = SYSTEM_PROMPT
    if guardrails:
        system_instr += f"\n\nAgent scope rules:\n{guardrails}"

    if evidence_in_system:
        # Put the (large, identical-per-agent) evidence in the system message
        # instead of the per-request user message. OpenAI's automatic prompt
        # caching only matches an identical prefix from the very start of the
        # request — history varies by session, so evidence placed after it
        # (as build_prompt does) would never hit the cache. Evidence in the
        # system message stays a stable, cacheable prefix across every
        # request to this agent, history or not.
        retrieved_context = "\n\n".join(
            f"Evidence {i} (section: {c.get('section') or 'unspecified'}):\n{c['text']}"
            for i, c in enumerate(chunks, start=1)
        )
        system_instr += f"\n\nRetrieved evidence:\n{retrieved_context}"
        prompt = f"Current request:\n{question}"
        if user_context:
            prompt = "Relevant user context:\n- " + "\n- ".join(user_context) + f"\n\n{prompt}"
    else:
        prompt = build_prompt(question, chunks, user_context=user_context, has_more=has_more)

    # Build multi-turn messages — system, then history turns, then current prompt
    messages: list[dict] = [{"role": "system", "content": system_instr}]
    messages.extend(_history_messages(history))
    messages.append({"role": "user", "content": prompt})

    for model_name in (models or get_answer_models()):
        print(f"Trying model: {model_name} | verify={verify} | max_completion_tokens=2048 | history={len(messages)-2} turns")
        try:
            if not verify:
                # Real token-level streaming, single model call. Trades away
                # the independent verify-and-correct pass (it can't run before
                # the user sees anything once tokens are streamed live) for
                # much lower time-to-first-token — used by the full-KB-context
                # pipeline, which already has the whole KB as evidence and
                # relies on the system prompt's own grounding rules instead.
                stream = _stream(
                    model=model_name,
                    messages=messages,
                    temperature=0.2,
                    max_completion_tokens=2048,
                    # one cache per agent and KB text: the whole KB is the system message's stable prefix
                    cache_key=(f"{_current_agent.get() or 'kb'}:{hashlib.md5(system_instr.encode()).hexdigest()[:16]}"
                               if evidence_in_system else None),
                )
                link_guard = _LinkGuard(
                    "\n".join(c.get("text", "") for c in chunks) + "\n" + guardrails
                )
                async for delta in stream:
                    if delta:
                        piece = link_guard.feed(delta)
                        if piece:
                            yield piece
                tail = link_guard.feed("", final=True)
                if tail:
                    yield tail

                if _DEBUG:
                    yield _debug_footer(chunks)
                return

            full = ""
            stream = _stream(
                model=model_name,
                messages=messages,
                temperature=0.2,
                max_completion_tokens=2048,
            )
            async for delta in stream:
                if delta:
                    full += delta

            full = await _verify_answer(
                question,
                full,
                chunks,
                guardrails,
                user_context,
            )
            print(f"  [{model_name}] {full[:120]}...")

            # Stream word-by-word for natural UI feel
            words = full.split(" ")
            for i, word in enumerate(words):
                yield ("" if i == 0 else " ") + word
                await asyncio.sleep(0.02)

            if _DEBUG:
                yield _debug_footer(chunks)
            return

        except Exception as e:
            if _is_quota_error(e) or _is_model_fallback_error(e):
                print(f"  {model_name} failed ({type(e).__name__}), trying next...")
                continue
            else:
                yield f"Error generating response: {e}"
                return

    yield "All available models are rate-limited. Please try again in a few minutes."
