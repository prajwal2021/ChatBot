"""Search in the products that are apps of their own (Texas Skills, Compass, RFI, Numen …), from the one search box.

KB Curation cannot see into those apps' databases, and should not: each keeps its own sign-in and its own rules. So a
product is searched by asking it, over HTTP, and showing what it answers with a link back into it.

Two kinds of source:

  skills     Texas Skills & Pathfinder's public API (occupations and skills). On when KB_SKILLS_API_URL is set.
  standard   any app that answers  GET <url>?q=<words>&limit=<n>  with  {"results": [{"title", "text", "href", "meta"}]},
             sent with  Authorization: Bearer <token>.  Listed in KB_SEARCH_SOURCES, a JSON list of
             {"key", "label", "url", "token", "who"}.

"who" says who gets a source's results here: "all" (anyone signed in: public data) or "admin" (the default: until the
apps share one sign-in, KB Curation cannot tell what a given person may see in another app, so only admins do).
A source that is slow or down is left out of that search; it never fails it.
"""
from __future__ import annotations

import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx

from .models import User

log = logging.getLogger(__name__)
TIMEOUT = 4.0                # seconds a product gets to answer


@dataclass(frozen=True)
class Source:
    key: str
    label: str
    url: str
    token: str = ""
    who: str = "admin"       # all | admin
    kind: str = "standard"   # standard | skills


def sources() -> list[Source]:
    out = []
    if (base := os.getenv("KB_SKILLS_API_URL", "").strip().rstrip("/")):
        out.append(Source("skills", "Texas Skills & Pathfinder", base, who="all", kind="skills"))
    try:
        listed = json.loads(os.getenv("KB_SEARCH_SOURCES", "") or "[]")
    except json.JSONDecodeError:
        log.warning("KB_SEARCH_SOURCES is not valid JSON: no extra search sources")
        listed = []
    for s in listed if isinstance(listed, list) else []:
        if isinstance(s, dict) and s.get("key") and s.get("url"):
            out.append(Source(str(s["key"])[:30], str(s.get("label") or s["key"])[:60], str(s["url"]).rstrip("/"), str(s.get("token") or ""),
                              "all" if s.get("who") == "all" else "admin"))
    return out


def _get(url: str, params: dict, token: str = "") -> dict:
    r = httpx.get(url, params=params, headers={"Authorization": f"Bearer {token}"} if token else {}, timeout=TIMEOUT, follow_redirects=False)
    r.raise_for_status()
    return r.json()


def _num(v) -> str:
    return f"{v:,.0f}" if isinstance(v, (int, float)) else "?"


def _skills(s: Source, q: str, limit: int) -> list[dict]:
    hits = []
    for o in (_get(f"{s.url}/api/occupations/texas-demand", {"q": q, "page_size": limit}).get("occupations") or [])[:limit]:
        pay = f" · median pay ${_num(o['median_annual_wage'])} a year" if o.get("median_annual_wage") else ""
        hits.append({"id": f"skills-o-{o.get('soc_code')}", "title": str(o.get("title") or ""), "href": "/texas-skills", "meta": "occupation",
                     "text": f"{_num(o.get('employment_2024'))} Texas jobs in 2024, {_num(o.get('employment_2034'))} projected for 2034 "
                             f"({o.get('percent_change', '?')}%){pay} · usual education: {o.get('education') or 'not given'}"})
    for k in (_get(f"{s.url}/api/skills/hard-skills-texas", {"q": q, "limit": limit}).get("items") or [])[:limit]:
        share = k.get("share_in_demand")
        hits.append({"id": f"skills-s-{k.get('name')}", "title": str(k.get("name") or ""), "href": "/texas-skills", "meta": "skill",
                     "text": (f"In demand in {share:.0%} of Texas jobs" if isinstance(share, (int, float)) else "A skill in Texas job data")
                             + (f" · includes {', '.join(k['members'][:5])}" if k.get("members") else "")})
    return hits[:limit]


def _standard(s: Source, q: str, limit: int) -> list[dict]:
    rows = _get(s.url, {"q": q, "limit": limit}, s.token).get("results") or []
    return [{"id": f"{s.key}-{i}", "title": str(r.get("title") or "")[:300], "text": str(r.get("text") or "")[:400], "href": str(r.get("href") or ""),
             "meta": str(r.get("meta") or "")[:60]} for i, r in enumerate(rows[:limit]) if isinstance(r, dict) and r.get("title")]


def search(user: User, q: str, limit: int = 6) -> list[dict]:
    """Hits from every product this person may search here, each with "kb" (the product) and "external": the link leaves
    KB Curation. Products are asked at the same time."""
    mine = [s for s in sources() if s.who == "all" or user.is_admin]
    if not mine or not q.strip():
        return []

    def ask(s: Source) -> list[dict]:
        try:
            hits = (_skills if s.kind == "skills" else _standard)(s, q, limit)
        except Exception as e:                                # noqa: BLE001  a product that is down is left out, the search goes on
            log.info("search source %s left out: %s", s.key, type(e).__name__)
            return []
        return [{**h, "kb": s.label, "external": True} for h in hits if h["href"].startswith(("/", "https://"))]

    with ThreadPoolExecutor(max_workers=min(len(mine), 6)) as pool:
        return [h for hits in pool.map(ask, mine) for h in hits]
