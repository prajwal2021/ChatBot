"""Chatbots spun up in KB Curation (its "Web chatbot" page), served without a code change.

KB Curation lists them at GET /api/chatbot-feed (feed token). Each one becomes an entry of AGENTS, answering from its
knowledge base through the same feed as the built-in chatbots (main._check_agent). The last list is kept on disk so the
chatbots are there again right after a restart, before KB Curation is asked. The chatbots written in agents_config.py
are never replaced or removed from here.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from agents_config import AGENTS

logger = logging.getLogger(__name__)

BUILTIN = frozenset(AGENTS)                       # the chatbots in agents_config.py, as the server started
KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_TEXT = 4000                                      # longest text kept from a field (rules, greeting, …)
_loaded: set[str] = set()                         # the keys added from KB Curation, now in AGENTS


def collection_for(key: str) -> str:
    return "kbc_" + key.replace("-", "_")


def config_for(d: dict) -> dict | None:
    """One chatbot from KB Curation as an AGENTS entry, or None when it can't be served (bad key, a built-in name)."""
    key = str(d.get("key") or "").strip().lower()
    if not KEY.match(key) or key in BUILTIN:
        return None
    name = str(d.get("display_name") or key).strip()[:120]
    full = bool(d.get("full_kb", True))
    words = [w for w in (d.get("scope_words") or []) if isinstance(w, str) and re.fullmatch(r"[a-z0-9][a-z0-9+\-]{2,40}", w)][:40]
    contact = {k: str(v).strip()[:300] for k, v in (d.get("contact") or {}).items() if k in ("phone", "email", "url") and str(v).strip()}
    return {
        "collection": collection_for(key),
        "display_name": name,
        "description": str(d.get("description") or "").strip()[:_TEXT],
        "tagline": str(d.get("tagline") or "").strip()[:_TEXT],
        "kb_folder": "",
        "kb_url": "",
        # small knowledge bases are handed to the model whole; large ones answer from whole articles, as LMS does
        "full_kb_context": full,
        "article_context": not full,
        "greeting": str(d.get("greeting") or "").strip()[:_TEXT],
        "suggestions": [str(s).strip()[:200] for s in (d.get("suggestions") or []) if str(s).strip()][:4],
        "routing_terms": [],             # never takes questions away from another chatbot
        "refer_out": False,              # and never sends its own visitors elsewhere
        "scope_terms": [rf"\b{re.escape(w)}\b" for w in words],
        "contact": contact,
        "guardrails": str(d.get("guardrails") or f"You are the {name} assistant for Texas Tech University. "
                          "Only answer questions using the knowledge base.").strip()[:_TEXT],
        "dynamic": True,
    }


def apply(listed: list[dict]) -> tuple[list[str], list[str], list[str]]:
    """Make AGENTS match KB Curation's list: (added, changed, removed) keys. Built-in chatbots are left alone."""
    fresh: dict[str, dict] = {}
    for d in listed or []:
        cfg = config_for(d) if isinstance(d, dict) else None
        if cfg:
            fresh[str(d["key"]).strip().lower()] = cfg
    added, changed, removed = [], [], []
    for key, cfg in fresh.items():
        if key not in AGENTS:
            added.append(key)
        elif AGENTS[key] != cfg:
            changed.append(key)
        AGENTS[key] = cfg
        _loaded.add(key)
    for key in sorted(_loaded - set(fresh)):
        if AGENTS.get(key, {}).get("dynamic"):
            AGENTS.pop(key, None)
            removed.append(key)
        _loaded.discard(key)
    return added, changed, removed


def is_dynamic(key: str) -> bool:
    return bool(AGENTS.get(key, {}).get("dynamic"))


def save(path: Path, listed: list[dict]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(listed, indent=2, sort_keys=True), encoding="utf-8")
    except Exception as e:  # noqa: BLE001 - the list comes again at the next check
        logger.warning(f"Chatbots from KB Curation: not saved ({e})")


def load(path: Path) -> list[str]:
    """The chatbots of the last list, at startup. Keys added."""
    try:
        listed = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Chatbots from KB Curation: saved list not read ({e})")
        return []
    return apply(listed if isinstance(listed, list) else [])[0]
