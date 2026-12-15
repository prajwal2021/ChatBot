"""Choosing a chatbot's first test questions from real ones it answered well (no database, so it can be tried alone).

The most-asked subjects come first: questions are grouped by meaning and each group gives one question, its newest,
with that answer as the reference. Only short questions (max_words) are used: long ones tell one family's story, often
with a child's name, and questions with an email, phone number or ID-like number are skipped, so no one's details end
up in a test set. Subjects asked once come last. "decline" picks (questions it said it couldn't answer) are off by
default: those are usually gaps in the KB, not questions it should refuse."""
from __future__ import annotations

import re
from collections.abc import Callable

import numpy as np

PERSONAL = re.compile(r"\S+@\S+\.\w+|\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}|\b[Rr]?\d{7,}\b")


def pick(rows: list[dict], embed: Callable[[list[str]], list | None], size: int = 50, declines: int = 0,
         similar: float = 0.8, skip: set[str] | None = None, max_words: int = 20) -> list[tuple[dict, str]]:
    """rows: [{question, answer, answered, ok, asked_at}] → [(row, "answer" | "decline")], biggest subjects first."""
    skip = skip or set()
    good = [r for r in rows if r.get("ok") and (r.get("question") or "").strip() and (r.get("answer") or "").strip()
            and 3 <= len(r["question"].split()) <= max_words and r["question"].strip().lower() not in skip
            and not PERSONAL.search(r["question"])]
    picks: list[tuple[dict, str]] = []
    for want, kind, n in ((True, "answer", size - declines), (False, "decline", declines)):
        pool = [r for r in good if bool(r.get("answered", True)) == want]
        if not pool or n <= 0:
            continue
        vecs = embed([r["question"] for r in pool]) or [None] * len(pool)
        groups: list[dict] = []
        for r, v in zip(pool, vecs):
            v = None if v is None else np.asarray(v, dtype=np.float32) / (float(np.linalg.norm(v)) or 1.0)
            best = None
            if v is not None:
                for g in groups:
                    if g["c"] is not None and float(np.dot(v, g["c"])) >= similar:
                        best = g
                        break
            if best is None:
                groups.append({"c": v, "rows": [r]})
            else:
                best["rows"].append(r)
        groups.sort(key=lambda g: -len(g["rows"]))
        for g in groups[:n]:
            picks.append((max(g["rows"], key=lambda r: str(r.get("asked_at") or "")), kind))
    return picks
