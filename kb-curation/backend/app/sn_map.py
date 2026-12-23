"""Find the web pages each published article should watch, and link them (the ServiceNow section's Watched web pages).

For every published article that no watched page covers:
  1. candidates are the web addresses in the article's own text (followed through their redirects), the pages of the
     TTU sites whose text is closest to the article, and, for a help center the knowledge base already links to
     (the Canvas guides), the guide whose title is closest to the article's;
  2. each candidate is read the way the hourly check reads it, so a page that cannot be read is never linked;
  3. a page is kept only when it is the source for the article:
       - a page that holds the article's own text (at least half of its sentences, word for word), or
       - a page whose main topic is the article's main topic and that states at least two specific facts or steps
         the article gives (the AI decides). A page about a side step, a prerequisite, a related task or another
         program fails, and so do hubs, menus and home pages;
  4. the article gets a link of its own to its best pages (two at most).
Nothing else is taken from the sites: a linked page is only ever compared with the articles it was linked for.

    python -m app.sn_map                 # a dry run for every knowledge base: what would be linked, and why
    python -m app.sn_map --kb lms --apply

The server also does this by itself every Sunday at 2 a.m. (Lubbock) for articles published since, and for knowledge
bases added since, so nobody has to link pages by hand. KB_LINK_MAPPING=off in backend/.env turns that off.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time as clock, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ai, personal, servicenow as sn
from .config import DATA_DIR, SN_INSTANCE, USER_AGENT
from .crawler import FILE_EXT, canon, crawl
from .db import SessionLocal
from .models import Chatbot, SnArticle, SnCategory, SnLink, Source, now

log = logging.getLogger(__name__)
ACTOR = sn.MAPPED_BY
PER_ARTICLE = 2            # links an article gets at most
CITED = 6                  # addresses from the article's own text that are read
NEAR = 3                   # closest site pages that are read
NEAR_MIN = 0.42            # cosine below which a site page is not worth reading
GUIDES = 3                 # closest guides by title that are read
GUIDE_MIN = 0.5            # cosine below which a guide's title is not close enough to read it
JUDGED = 6                 # pages the AI is shown for one article
MIN_WORDS = 40             # an article with less text than this says too little to find its source
VERBATIM = 0.5             # share of the article's sentences a page must hold to count as its text
ARTICLE_CHARS, PAGE_CHARS = 7000, 6000

# Never a source page: media, sign-in apps, social sites, link wrappers and ServiceNow itself (articles came from it
# once and are never synced with it again).
NEVER = re.compile(r"(^|\.)(screensteps\.com|screenstepslive\.com|guidde\.com|youtube\.com|youtu\.be|vimeo\.com|v-cdn\.net|"
                   r"safelinks\.protection\.outlook\.com|creativecommons\.org|instructuremedia\.com|focusschoolsoftware\.com|"
                   r"blackboard\.com|texastech\.instructure\.com|service-now\.com|facebook\.com|twitter\.com|x\.com|linkedin\.com|"
                   r"instagram\.com|google\.com|office\.com|microsoft\.com|live\.com|zoom\.us|site\.com|salesforce-sites\.com|"
                   r"mbsdirect\.net|support\.k12\.ttu\.edu|eraider\.ttu\.edu|raiderlink\.ttu\.edu)$", re.I)
URL = re.compile(r"https?://[^\s)\]>\"'<]+")
GUIDE = re.compile(r"/kb/articles/(\d+)")       # a help-center article's address: the number is the article, the rest varies


def host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


is_ttu = sn.is_ttu


def page_key(url: str) -> str:
    """One name for a page that has several addresses (a guide reached by its old address, a redirect or another path)."""
    m = GUIDE.search(urlsplit(url).path)
    return f"{host(url)}#{m.group(1)}" if m else url


def text_of(a: SnArticle) -> tuple[str, str]:
    """The published article: its title and text (a pending change is not what the page is matched with)."""
    return a.title or a.p_title or "", a.content or a.p_content or ""


def usable(url: str) -> bool:
    h = host(url)
    sn_host = host(SN_INSTANCE if "//" in (SN_INSTANCE or "") else f"https://{SN_INSTANCE}") if SN_INSTANCE else ""
    return bool(h) and not NEVER.search(h) and h != sn_host and not FILE_EXT.search(urlsplit(url).path)


def cited(content: str | None) -> list[str]:
    """The web addresses in an article's text that could be a source page, in the order they appear."""
    out: list[str] = []
    for u in URL.findall(content or ""):
        c = canon(u.rstrip(".,;:!?*_"))
        if c and usable(c) and c not in out:
            out.append(c)
    return out[:CITED]


# ── how much of an article's text a page holds ─────────────────────────────────

def _plain(text: str) -> str:
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text or "")              # images
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)                   # links keep their words
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def sentences(text: str) -> list[str]:
    """An article's sentences of five words or more, as plain lower-case words."""
    out = []
    for line in (text or "").splitlines():
        for s in re.split(r"(?<=[.!?])\s+", line):
            p = _plain(s)
            if len(p.split()) >= 5:
                out.append(p)
    return out


def verbatim_share(article: str, page: str) -> float:
    """The share of the article's sentences found word for word on the page (0 when the article has too few)."""
    sents = sentences(article)
    if len(sents) < 4:
        return 0.0
    hay = " " + _plain(page) + " "
    return sum(1 for s in sents if f" {s} " in hay) / len(sents)


# ── the pages that exist ───────────────────────────────────────────────────────

def site_pages(roots: list[str], max_pages: int = 900) -> list[dict]:
    """Every readable page under these site roots: [{url, title, text}]."""
    out: dict[str, dict] = {}
    for root in roots:
        for f in crawl(root, max_pages).values():
            if f.kind == "page" and f.data and len(f.data.get("text") or "") >= 200:
                out.setdefault(f.url, {"url": f.url, "title": f.data["title"], "text": f.data["text"]})
    return list(out.values())


def guide_index(seeds: list[str], get=None) -> list[dict]:
    """The guides a help center lists beside each of its articles (its table of contents): [{url, title}], read from
    one page per site among these addresses. Empty when none of them is a help-center article."""
    def fetch(url: str) -> tuple[str, str]:
        r = httpx.get(url, follow_redirects=True, timeout=40, headers={"User-Agent": USER_AGENT})
        r.raise_for_status()
        return str(r.url), r.text

    from bs4 import BeautifulSoup
    from urllib.parse import urljoin
    out: dict[str, dict] = {}
    done: set[str] = set()
    for seed in seeds:
        if host(seed) in done or is_ttu(seed) or not GUIDE.search(seed) or not usable(seed) or not sn.public_address(seed):
            continue
        try:
            final, html = (get or fetch)(seed)
        except (httpx.HTTPError, ValueError):
            continue
        done.add(host(seed))
        for a in BeautifulSoup(html, "lxml").find_all("a", href=True):
            url = canon(urljoin(final, a["href"]))
            title = " ".join(a.get_text(" ", strip=True).split())
            if url and host(url) == host(final) and GUIDE.search(url) and len(title) >= 12 and usable(url):
                out.setdefault(page_key(url), {"url": url, "title": title})
    return list(out.values())


class Reader:
    """Reads candidate pages once each, the way the hourly check reads them. A page that fails gives None."""

    def __init__(self, fetch=None):
        self.fetch = fetch or sn._fetch
        self.pages: dict[str, dict | None] = {}
        self.lock = threading.Lock()

    def seed(self, pages: list[dict]) -> None:
        for p in pages:
            self.pages[p["url"]] = {"url": p["url"], "title": p["title"], "text": p["text"]}

    def read(self, url: str) -> dict | None:
        with self.lock:
            if url in self.pages:
                return self.pages[url]
        try:
            d = self.fetch(url)
            final = canon(d.get("final") or url) or url
            page = {"url": final, "title": d["title"], "text": d["text"]} if usable(final) else None
        except (httpx.HTTPError, sn.SnError, ValueError):
            page = None
        with self.lock:
            self.pages[url] = page
            if page:
                self.pages.setdefault(page["url"], page)
        return page


# ── the decision ───────────────────────────────────────────────────────────────

JUDGE = ("You decide which web pages are the source of one help-desk knowledge article: the page the article was written from, "
         "so that an edit to the page could make the article wrong. Judge only from the texts given; never assume a fact that is "
         "not written in both.\n"
         "First name the article's main topic in a few words (the one task, program, policy or service it is about), then each "
         "page's main topic the same way.\n"
         "direct: the page's main topic IS the article's main topic (the how-to for the same task, the page of the same program, "
         "policy or service; most of the article could have been written from it) AND the page states at least two specific "
         "facts or steps that are written in the article (fees, dates, deadlines, requirements, steps of the procedure, names, "
         "phone numbers, emails).\n"
         "related: the page's main topic is something else that the article only touches: one technique or section of a broader "
         "article, a side step, a prerequisite, an optional extra, the opposite or a neighbouring task, or another program or "
         "school. Similar steps or shared wording do not make it direct.\n"
         "none: a home page, menu, list of links or unrelated page.\n"
         "Be strict: when unsure between direct and related, answer related. Usually at most one page is direct, often none. "
         "List the shared facts in a few words each, only ones you can point to in both texts.\n"
         'Respond with JSON: {"article_topic": "", "pages": [{"n": 1, "page_topic": "", "match": "direct|related|none", '
         '"shared": [""], "why": ""}]}')


def judge(article: SnArticle, pages: list[dict]) -> dict[int, dict]:
    """{index in pages: {"match", "shared", "why"}} from one AI call."""
    title, content = text_of(article)
    user = f"ARTICLE: {title}\n{(content or '')[:ARTICLE_CHARS]}\n\n" + "\n\n".join(
        f"PAGE {i + 1}: {p['url']}\nTITLE: {p['title']}\n{p['text'][:PAGE_CHARS]}" for i, p in enumerate(pages))
    out = ai.ask_json(JUDGE, user, kind="main", max_tokens=1500, timeout=120, area="sn_map")
    res: dict[int, dict] = {}
    for x in out.get("pages") or []:
        if isinstance(x, dict) and str(x.get("n", "")).isdigit() and 1 <= int(x["n"]) <= len(pages):
            res[int(x["n"]) - 1] = {"match": x.get("match") if x.get("match") in ("direct", "related", "none") else "none",
                                    "shared": [str(s)[:120] for s in (x.get("shared") or [])[:5]], "why": str(x.get("why") or "")[:300]}
    return res


ORIGINS = {"guide": "the guide for the same task", "cited": "cited in the article", "site": "closest site page"}


def pages_for(article: SnArticle, reader: Reader, near: list[dict], guides: list[dict] | None = None,
              proper: dict[str, str] | None = None) -> dict:
    """The pages one article should watch: {"links": [{url, how, why}], "looked_at": n, "note": "", "seen": [...]}
    (seen: every page that was read for it, and what was made of it, for the report).
    near: the closest site pages; guides: the help-center guides whose titles are closest to the article's;
    proper: {page_key: the address the help center lists a guide under}, used instead of a redirect's address."""
    title, content = text_of(article)
    text = f"{title}\n{content}"
    cands: dict[str, dict] = {}                               # page_key -> {page, origin, share}
    for url, origin in ([(g["url"], "guide") for g in guides or []] + [(u, "cited") for u in cited(content)]
                        + [(p["url"], "site") for p in near]):
        page = reader.read(url)
        if not page:
            continue
        key = page_key(page["url"])
        old = cands.get(key)
        if old is None:
            cands[key] = {"page": page, "origin": origin, "share": verbatim_share(text, page["text"])}
        elif old["page"]["url"].rstrip("/").endswith("unknown") and not page["url"].rstrip("/").endswith("unknown"):
            old["page"] = page                                # the same guide under its proper address
    if not cands:
        return {"links": [], "looked_at": 0, "note": "No public web page to compare it with."}
    if len(_plain(content).split()) < MIN_WORDS:
        return {"links": [], "looked_at": len(cands), "note": "The article has too little text to tell which page it comes from."}
    kept = [{"url": c["page"]["url"], "how": "same text", "score": 2 + c["share"],
             "why": f"{round(c['share'] * 100)}% of the article's sentences are on the page word for word."}
            for c in cands.values() if c["share"] >= VERBATIM]
    # the AI only judges TTU pages and help-center guides; any other site must hold the article's own text
    ask = sorted((c for c in cands.values() if c["share"] < VERBATIM and (is_ttu(c["page"]["url"]) or GUIDE.search(c["page"]["url"]))),
                 key=lambda c: (-c["share"], list(ORIGINS).index(c["origin"])))[:JUDGED]
    if ask and len(kept) < PER_ARTICLE:
        verdicts = judge(article, [c["page"] for c in ask])
        for i, c in enumerate(ask):
            v = verdicts.get(i)
            c["match"] = v["match"] if v else "not judged"
            if v and v["match"] == "direct" and len(v["shared"]) >= 2:
                kept.append({"url": c["page"]["url"], "how": ORIGINS[c["origin"]], "score": 1 + c["share"] + min(len(v["shared"]), 5) / 100,
                             "why": (v["why"] + " Shared: " + "; ".join(v["shared"])).strip()[:400]})
    kept.sort(key=lambda k: -k["score"])
    for k in kept:
        k["url"] = (proper or {}).get(page_key(k["url"]), k["url"])
    note = "" if kept else "No page is the source of this article's specific facts."
    seen = [{"url": c["page"]["url"], "from": c["origin"], "same_text": round(c["share"], 2), "match": c.get("match", "")} for c in cands.values()]
    return {"links": [{k: v for k, v in x.items() if k != "score"} for x in kept[:PER_ARTICLE]], "looked_at": len(cands), "note": note,
            "seen": seen}


# ── a whole knowledge base ─────────────────────────────────────────────────────

def uncovered(db: Session, bot: Chatbot) -> list[SnArticle]:
    """Published articles that no watched page is compared with."""
    covered: set[int] = set()
    for link in db.scalars(select(SnLink).where(SnLink.chatbot_id == bot.id)):
        covered |= {a.id for a in sn._articles_for(db, link)}
    q = select(SnArticle).where(SnArticle.chatbot_id == bot.id, SnArticle.status == "published", SnArticle.category_id.is_not(None))
    return [a for a in db.scalars(q.order_by(SnArticle.id)) if a.id not in covered]


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n else v


def nearest(articles: list[SnArticle], pages: list[dict]) -> dict[int, list[dict]]:
    """For each article, the site pages closest to it in meaning ({} when embeddings are off)."""
    if not articles or not pages:
        return {}
    pv = personal.embed([f"{p['title']}\n{p['text'][:6000]}" for p in pages])
    av = personal.embed(["\n".join(text_of(a))[:6000] for a in articles])
    if not pv or not av:
        return {}
    pm = np.stack([_unit(v) for v in pv])
    out: dict[int, list[dict]] = {}
    for a, v in zip(articles, av):
        sims = pm @ _unit(v)
        out[a.id] = [pages[i] for i in np.argsort(-sims)[:NEAR] if sims[i] >= NEAR_MIN]
    return out


def task(title: str) -> str:
    """An article's title as the task it is about: 'Canvas - How to export grades' -> 'How to export grades'."""
    return re.sub(r"^\s*(canvas|raidercanvas)\s*[-:–]\s*", "", title or "", flags=re.I).strip() or (title or "")


def nearest_guides(articles: list[SnArticle], index: list[dict]) -> dict[int, list[dict]]:
    """For each article, the guides whose titles are closest to its own title."""
    if not articles or not index:
        return {}
    gv = personal.embed([g["title"] for g in index])
    av = personal.embed([task(text_of(a)[0]) for a in articles])
    if not gv or not av:
        return {}
    gm = np.stack([_unit(v) for v in gv])
    out: dict[int, list[dict]] = {}
    for a, v in zip(articles, av):
        sims = gm @ _unit(v)
        out[a.id] = [index[i] for i in np.argsort(-sims)[:GUIDES] if sims[i] >= GUIDE_MIN]
    return out


def plan(db: Session, bot: Chatbot, site: list[dict], reader: Reader, limit: int | None = None, workers: int = 4,
         index: list[dict] | None = None, skip: set[int] | None = None) -> list[dict]:
    """What would be linked for this knowledge base: one row per uncovered article.
    index: the help-center guides to match by title (default: read from a guide this knowledge base already links to);
    skip: articles not to look at (already tried, and unchanged since)."""
    arts = [a for a in uncovered(db, bot) if not skip or a.id not in skip][:limit]
    own = [canon(x.url) or x.url for x in db.scalars(select(Source).where(Source.chatbot_id == bot.id))]
    if own:                                               # a knowledge base with a site of its own is matched with that site only
        site = [p for p in site if any(p["url"].startswith(root) for root in own)]
    near = nearest(arts, site)
    if index is None:
        index = guide_index([l.url for l in db.scalars(select(SnLink).where(SnLink.chatbot_id == bot.id).order_by(SnLink.id))])
    guides = nearest_guides(arts, index)
    proper = {page_key(g["url"]): g["url"] for g in index}
    cats = {c.id: c.path for c in db.scalars(select(SnCategory).where(SnCategory.chatbot_id == bot.id))}

    def one(a: SnArticle) -> dict:
        row = {"kb": bot.key, "article_id": a.id, "number": a.number, "title": text_of(a)[0], "category_id": a.category_id,
               "category": cats.get(a.category_id, "")}
        try:
            return {**row, **pages_for(a, reader, near.get(a.id, []), guides.get(a.id, []), proper)}
        except ai.AIError as e:
            return {**row, "links": [], "looked_at": 0, "note": f"The AI could not judge it: {e}"[:200]}

    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(one, arts))


def apply(db: Session, bot: Chatbot, rows: list[dict], actor: str = ACTOR) -> int:
    """Add the planned links, due for their first read now. Returns how many were added.
    A page that is the source for one article of a category is pinned to that article; for several articles of the
    same category it becomes one link on the category (a page can be linked to a category only once)."""
    want: dict[tuple[int, str], list[int]] = {}
    for r in rows:
        a = db.get(SnArticle, r["article_id"])
        if a is None or a.chatbot_id != bot.id or a.status != "published" or not a.category_id:
            continue
        for x in r["links"]:
            url = canon(x["url"])
            if url and sn.public_address(url):
                key = next((k for k in want if k[0] == a.category_id and page_key(k[1]) == page_key(url)), (a.category_id, url))
                want.setdefault(key, []).append(a.id)
    added = 0
    have: dict[int, set[str]] = {}
    for link in db.scalars(select(SnLink).where(SnLink.chatbot_id == bot.id)):
        have.setdefault(link.category_id, set()).add(page_key(link.url))
    for (category_id, url), ids in want.items():
        if page_key(url) in have.get(category_id, set()):
            continue                                      # already watched for this category or another article of it
        have.setdefault(category_id, set()).add(page_key(url))
        db.add(SnLink(chatbot_id=bot.id, category_id=category_id, article_id=ids[0] if len(ids) == 1 else None, url=url,
                      created_by=actor, next_run_at=now()))  # the scheduler reads it within the minute
        added += 1
    if added:
        sn.record(db, bot.id, "links_mapped", actor, f"Linked {added} web page{'s' if added != 1 else ''} to the articles they are the source for")
    db.commit()
    return added


def roots(db: Session) -> list[str]:
    """The TTU sites the knowledge bases were built from (the website sources on record)."""
    return list(dict.fromkeys(s.url for s in db.scalars(select(Source).order_by(Source.id))))


# ── a page that moved ──────────────────────────────────────────────────────────

GONE = re.compile(r"HTTP (404|410)\b")


def _same_title(a: str | None, b: str | None) -> bool:
    return bool(_plain(a or "")) and _plain(a or "") == _plain(b or "")


def follow_moved(db: Session, bot: Chatbot, reader: Reader, index: list[dict] | None = None, actor: str = ACTOR) -> int:
    """Links whose page is gone (404 or 410) follow it to its new address: the help-center guide with the same title,
    or else the page found again for the article the link is pinned to. What was last read from the old address is
    kept, so the next check compares the new page with it and the AI proposes whatever the articles now need.
    Returns how many links moved."""
    dead = [l for l in db.scalars(select(SnLink).where(SnLink.chatbot_id == bot.id, SnLink.status == "error").order_by(SnLink.id))
            if GONE.search(l.error or "")]
    if not dead:
        return 0
    if index is None:
        index = guide_index([l.url for l in db.scalars(select(SnLink).where(SnLink.chatbot_id == bot.id, SnLink.status == "ok").order_by(SnLink.id))])
    proper = {page_key(g["url"]): g["url"] for g in index}
    moved = 0
    for link in dead:
        target = next((g["url"] for g in index if _same_title(g["title"], link.title) and page_key(g["url"]) != page_key(link.url)), None)
        if not target and link.article_id:
            a = db.get(SnArticle, link.article_id)
            if a is not None and a.status == "published":
                found = pages_for(a, reader, [], nearest_guides([a], index).get(a.id, []), proper)["links"]
                target = found[0]["url"] if found else None
        page = reader.read(target) if target else None
        new = canon(page["url"]) if page else None
        if not new or page_key(new) == page_key(link.url) or not sn.public_address(new):
            continue
        new = proper.get(page_key(new), new)
        other = next((o for o in db.scalars(select(SnLink).where(SnLink.category_id == link.category_id, SnLink.id != link.id))
                      if page_key(o.url) == page_key(new)), None)
        old_url = link.url
        if other is not None:                             # the new address is already watched for this category
            if other.article_id and other.article_id != link.article_id:
                other.article_id = None                   # it now stands for both articles (a page is linked to a category once)
            db.delete(link)
        else:
            link.url, link.status, link.error, link.next_run_at = new, "pending", None, now()
        sn.record(db, bot.id, "link_moved", actor, f"The page {old_url} is gone; its link now follows {new}")
        moved += 1
    db.commit()
    return moved


# ── by itself, once a week ─────────────────────────────────────────────────────

TRIED = Path(DATA_DIR) / "link-mapping-tried.json"     # {article id: its updated_at when no source page was found for it}
WEEKDAY, HOUR = 6, 2                                     # Sunday, 2 a.m. Lubbock: before the daily checks of other sites at 3


def _tried() -> dict[str, str]:
    try:
        return json.loads(TRIED.read_text())
    except (OSError, ValueError):
        return {}


def run_all(db: Session, actor: str = ACTOR) -> dict:
    """Map every knowledge base's uncovered articles and add the links. An article that found no page is remembered,
    and looked at again only after it changes. Links whose page moved follow it first.
    Returns {kb key: {"looked_at", "linked", "added"}}."""
    tried = _tried()
    site = site_pages(roots(db))
    reader = Reader()
    reader.seed(site)
    out: dict[str, dict] = {}
    for bot in list(db.scalars(select(Chatbot).order_by(Chatbot.id))):
        moved = follow_moved(db, bot, reader)
        stamp = {a.id: a.updated_at.isoformat() for a in uncovered(db, bot)}
        rows = plan(db, bot, site, reader, skip={i for i, at in stamp.items() if tried.get(str(i)) == at})
        added = apply(db, bot, rows, actor)
        for r in rows:
            if r["links"]:
                tried.pop(str(r["article_id"]), None)
            elif not r["note"].startswith("The AI could not"):     # a failed AI call is tried again next time
                tried[str(r["article_id"])] = stamp[r["article_id"]]
        out[bot.key] = {"looked_at": len(rows), "linked": sum(1 for r in rows if r["links"]), "added": added, **({"moved": moved} if moved else {})}
    try:
        TRIED.parent.mkdir(parents=True, exist_ok=True)
        TRIED.write_text(json.dumps(tried))
    except OSError:
        log.warning("link mapping: could not save %s", TRIED)
    return out


def next_run(t: datetime) -> datetime:
    """The first Sunday 2 a.m. (Lubbock) strictly after t."""
    day = t.astimezone(sn.TZ).date()
    for i in range(8):
        d = day + timedelta(days=i)
        slot = datetime.combine(d, clock(HOUR), tzinfo=sn.TZ)
        if d.weekday() == WEEKDAY and slot > t:
            return slot
    raise AssertionError("unreachable: a Sunday comes within 8 days")


def _weekly() -> None:
    while True:
        time.sleep(max((next_run(now()) - now()).total_seconds(), 60))
        try:
            with SessionLocal() as db:
                log.info("link mapping: %s", run_all(db))
        except Exception:  # noqa: BLE001  (next week's run must still happen)
            log.exception("link mapping failed")


def start_background() -> None:
    if os.getenv("KB_LINK_MAPPING", "on").strip().lower() not in ("off", "0", "false", "no") and ai.enabled():
        threading.Thread(target=_weekly, name="link-mapping", daemon=True).start()


def main() -> None:
    ap = argparse.ArgumentParser(description="Link each uncovered published article to the web pages that are its source.")
    ap.add_argument("--kb", help="one knowledge base key (default: all)")
    ap.add_argument("--apply", action="store_true", help="add the links (default: only report)")
    ap.add_argument("--limit", type=int, help="only the first N uncovered articles of each knowledge base")
    ap.add_argument("--out", help="write the full report to this JSON file")
    ap.add_argument("--site", help="reuse a site inventory saved earlier with --save-site")
    ap.add_argument("--save-site", help="save the site inventory to this JSON file")
    args = ap.parse_args()
    report: list[dict] = []
    with SessionLocal() as db:
        if args.site:
            with open(args.site) as fh:
                site = json.load(fh)
        else:
            site = site_pages(roots(db))
        if args.save_site:
            with open(args.save_site, "w") as fh:
                json.dump(site, fh)
        print(f"site pages: {len(site)}")
        reader = Reader()
        reader.seed(site)
        bots = [b for b in db.scalars(select(Chatbot).order_by(Chatbot.id)) if not args.kb or b.key == args.kb]
        for bot in bots:
            rows = plan(db, bot, site, reader, args.limit)
            mapped = [r for r in rows if r["links"]]
            print(f"{bot.key}: {len(rows)} uncovered articles, {len(mapped)} get a page, {sum(len(r['links']) for r in mapped)} links")
            if args.apply:
                print(f"  added {apply(db, bot, rows)} links")
            report += rows
    if args.out:
        with open(args.out, "w") as fh:
            json.dump(report, fh, indent=1)


if __name__ == "__main__":
    main()
