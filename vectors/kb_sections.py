"""Which KB Curation article each part of the chatbot's knowledge base came from.

The chatbot reads its knowledge base as one Word document, so a retrieved passage only knows the opening line of the
block it sits in ("If asked questions about <title>, answer with"). KB Curation publishes, for every version it feeds
the chatbot, the list of those opening lines with the entry and article behind each. Kept here per agent, it lets the
logs and the traces AgentScope reads say which article an answer drew on, and which KB version was loaded."""
from __future__ import annotations

import json
import re
from pathlib import Path

_PATH = Path(__file__).parent / "logs" / "kb_sections.json"
_state: dict[str, dict] | None = None


def norm(line: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (line or "").lower()).strip()


def _load() -> dict[str, dict]:
    global _state
    if _state is None:
        try:
            _state = json.loads(_PATH.read_text(encoding="utf-8")) if _PATH.exists() else {}
        except Exception:
            _state = {}
    return _state


def _save() -> None:
    try:
        _PATH.parent.mkdir(parents=True, exist_ok=True)
        _PATH.write_text(json.dumps(_state or {}, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def store(agent: str, version: int, sections: list[dict]) -> None:
    """Keep the map for the version just loaded. sections: [{opener, title, entry_id, article_id, number}]."""
    by_opener = {}
    for s in sections:
        key = norm(s.get("opener"))
        if key:
            by_opener[key] = {k: s.get(k) for k in ("title", "entry_id", "article_id", "number")}
    _load()[agent] = {"version": version, "sections": by_opener}
    _save()


def clear(agent: str) -> None:
    """The agent no longer reads KB Curation (its SharePoint document is the source again)."""
    if _load().pop(agent, None) is not None:
        _save()


def version(agent: str) -> int | None:
    return (_load().get(agent) or {}).get("version")


def version_label(agent: str) -> str | None:
    v = version(agent)
    return f"v{v}" if v is not None else None


def article(agent: str, section: str | None) -> dict | None:
    """{title, entry_id, article_id, number} for the block a passage sits in, or None when it is not known."""
    if not section:
        return None
    return ((_load().get(agent) or {}).get("sections") or {}).get(norm(section))
