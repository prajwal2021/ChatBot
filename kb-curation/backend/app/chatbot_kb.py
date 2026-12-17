"""The chatbot's own knowledge base, kept in step with KB Curation.

Import: the chatbot's Word document becomes entries, each filed under a chatbot category. An entry whose title
matches a published KB Curation article follows that article and sits in a category that mirrors the article's
category; the rest are grouped by the AI and their groups linked to the KB Curation categories on the same subject.

Flow: when a person publishes or retires an article in KB Curation, the entries that follow it get a proposed change
(or a new entry is proposed). Nothing in the chatbot KB changes until a reviewer approves it here. Publishing saves a
numbered snapshot inside the app; the live chatbot is not touched."""
from __future__ import annotations

import difflib
import hashlib
import json
import logging
import re
import threading
import time

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import publish as web_publish, sn_ai
from .config import CHATBOT_FEED_TOKEN, KB_DOC_WATCH_MINUTES, kb_doc_url
from .db import SessionLocal
from .cb_docx import parse
from .models import Activity, CbCategory, CbEntry, CbEntryEvent, CbSource, CbVersion, Chatbot, SnArticle, SnCategory, SnVersion, now

LIVE_ARTICLE = ("published", "pending_retirement")       # an article students can see today
INTERNAL = "Internal only"
DIRECT_STATES = ("Published", "Pending retirement")   # release labels a direct chatbot may answer from (still published)
IN_KB = ("live",)                                         # entry states that are part of the chatbot KB
OTHER = "Other (from the chatbot document)"
UNFILED = "No category"
CLOSE = 0.86                                              # how alike two titles must be to count as the same article
IMG = re.compile(r"^!\[[^\]]*\]\([^)]*\)\s*$")


class CbError(Exception):
    pass


def record(db: Session, bot_id: int, action: str, actor: str, summary: str, **detail) -> None:
    db.add(Activity(chatbot_id=bot_id, area="chatbot", action=action, actor=actor, summary=summary, detail=detail))


def log(db: Session, e: CbEntry, action: str, actor: str = "system", **detail) -> None:
    db.add(CbEntryEvent(entry_id=e.id, action=action, actor=actor, detail=detail))


def norm(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def article_text(a: SnArticle) -> tuple[str, str]:
    """The article's published text as the chatbot would get it: no image lines (the chatbot KB is text only)."""
    lines = [ln for ln in (a.content or "").split("\n") if not IMG.match(ln.strip())]
    return (a.title or "").strip(), "\n".join(lines).strip()


def is_internal(a: SnArticle) -> bool:
    return INTERNAL in (a.labels or [])


def has_proposal(e: CbEntry) -> bool:
    return e.p_kind is not None


def clear_proposal(e: CbEntry) -> None:
    e.p_kind = e.p_title = e.p_content = e.p_reason = e.p_source_title = e.p_source_content = None
    e.p_edited = False


def todo_clause():
    return CbEntry.p_kind.is_not(None) & CbEntry.status.in_(("live", "proposed"))


def waiting(db: Session, bot_id: int) -> int:
    return db.scalar(select(func.count()).select_from(CbEntry).where(CbEntry.chatbot_id == bot_id, todo_clause())) or 0


# ── carrying a change in an article over to the entry that follows it ────────────────────────────────────────────

def _key(line: str) -> str:
    return norm(re.sub(r"^\s*(?:#{2,3} |- |\d+\. )", "", line))


def merge_delta(entry: str, old: str | None, new: str) -> tuple[str, bool]:
    """Apply what changed between two versions of an article (old → new) to the entry's own text.
    Returns (text, True) when every changed passage was found in the entry, so its other wording stays as it is;
    otherwise (new, False): the entry and the article have drifted apart, and the article's text is proposed whole."""
    if old is None:
        return new, False
    E, O, N = entry.split("\n"), old.split("\n"), new.split("\n")
    ek, ok = [_key(x) for x in E], [_key(x) for x in O]

    def locate(keys: list[str]) -> int | None:
        if not any(keys):
            return None
        hits = [i for i in range(len(ek) - len(keys) + 1) if ek[i:i + len(keys)] == keys]
        return hits[0] if len(hits) == 1 else None

    edits: list[tuple[int, int, list[str]]] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, O, N, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if tag in ("replace", "delete"):
            at = locate(ok[i1:i2])
            if at is None:
                return new, False
            edits.append((at, at + (i2 - i1), N[j1:j2]))
        else:                                             # insert: anchor on the line before it, else the line after
            before = locate([ok[i1 - 1]]) if i1 > 0 else None
            after = locate([ok[i1]]) if i1 < len(O) else None
            if before is not None:
                edits.append((before + 1, before + 1, N[j1:j2]))
            elif after is not None:
                edits.append((after, after, N[j1:j2]))
            else:
                return new, False
    edits.sort()
    if any(a[1] > b[0] for a, b in zip(edits, edits[1:])):
        return new, False
    for start, end, lines in reversed(edits):
        E[start:end] = lines
    return "\n".join(E).strip(), True


# ── categories ───────────────────────────────────────────────────────────────────────────────────────────────────

def _sn_cats(db: Session, bot_id: int) -> dict[int, SnCategory]:
    return {c.id: c for c in db.scalars(select(SnCategory).where(SnCategory.chatbot_id == bot_id))}


def _ancestors(cats: dict[int, SnCategory], cid: int | None) -> list[int]:
    """The category and its parents, nearest first."""
    out: list[int] = []
    while cid in cats and cid not in out:
        out.append(cid)
        cid = cats[cid].parent_id
    return out


def target_category(db: Session, bot: Chatbot, sn_category_id: int | None, actor: str = "Auto") -> CbCategory:
    """The chatbot category an article of this KB Curation category belongs in: the one linked to it (or to its
    nearest parent); a new category mirroring it when none is linked yet."""
    rows = list(db.scalars(select(CbCategory).where(CbCategory.chatbot_id == bot.id).order_by(CbCategory.position, CbCategory.id)))
    cats = _sn_cats(db, bot.id)
    for cid in _ancestors(cats, sn_category_id):
        linked = [r for r in rows if cid in (r.sn_category_ids or [])]
        if linked:
            return sorted(linked, key=lambda r: (r.origin != "curation", r.position, r.id))[0]
    if sn_category_id not in cats:
        row = next((r for r in rows if r.name == UNFILED), None)
        name, links = UNFILED, []
    else:
        row, name, links = None, cats[sn_category_id].path, [sn_category_id]
    if row is None:
        row = CbCategory(chatbot_id=bot.id, name=name, origin="curation", sn_category_ids=links, linked_by=actor,
                         position=max((r.position for r in rows), default=-1) + 1)
        db.add(row)
        db.flush()
    return row


GROUP_PROMPT = (
    "You organise a university chatbot's knowledge base. You get its entries that are not filed yet (id, title, how the "
    "text starts) and the categories of the official knowledge base (id, path). Put every entry in exactly one group.\n"
    "- If an entry clearly belongs under one official category, group it under that category: set \"name\" to that "
    "category's path exactly and list its id in \"curation_category_ids\".\n"
    "- Otherwise group entries by what they are (for example \"Graduate certificates\", \"Master's degrees\", "
    "\"Bachelor's degrees\", \"Doctoral degrees\"), with a short plain name, and list the ids of the official categories "
    "that cover the same subject (so a change there should reach this group). Use an empty list when none fits. "
    "Do not invent ids.\n"
    "- Prefer a few meaningful groups over many tiny ones.\n"
    'Answer with JSON: {"groups": [{"name": "...", "curation_category_ids": [1], "entry_ids": [1, 2]}]}'
)


def group_with_ai(entries: list[dict], sn_cats: dict[int, SnCategory]) -> list[dict]:
    """[{name, sn_category_ids, idx: [entry indexes]}] for entries no article matched. Without the AI: one unlinked group."""
    fallback = [{"name": OTHER, "sn_category_ids": [], "idx": [e["i"] for e in entries], "by": "system"}]
    if not entries or not sn_ai.enabled():
        return fallback if entries else []
    try:
        ans = sn_ai._chat(GROUP_PROMPT, json.dumps({
            "official_categories": [{"id": c.id, "path": c.path} for c in sorted(sn_cats.values(), key=lambda c: c.path.lower()) if c.active],
            "entries": [{"id": e["i"], "title": e["title"], "starts": re.sub(r"\s+", " ", e["content"])[:240]} for e in entries]}, ensure_ascii=False))
    except sn_ai.AIError:
        return fallback
    known, seen, out = {e["i"] for e in entries}, set(), []
    for g in ans.get("groups") or []:
        idx = [i for i in g.get("entry_ids") or [] if i in known and i not in seen]
        if not idx or not str(g.get("name") or "").strip():
            continue
        seen.update(idx)
        out.append({"name": re.sub(r"\s+", " ", str(g["name"])).strip()[:120], "idx": idx, "by": "AI",
                    "sn_category_ids": [c for c in dict.fromkeys(g.get("curation_category_ids") or []) if c in sn_cats]})
    rest = [i for i in sorted(known) if i not in seen]
    if rest:
        out.append({"name": OTHER, "sn_category_ids": [], "idx": rest, "by": "system"})
    return out


# ── import ───────────────────────────────────────────────────────────────────────────────────────────────────────

def match_articles(parsed: list[dict], articles: list[SnArticle]) -> list[tuple[SnArticle | None, str | None]]:
    """For each parsed entry: the live article with the same title (exactly, or very nearly), and how it matched."""
    by: dict[str, SnArticle] = {}
    for a in articles:
        by.setdefault(norm(a.title), a)
    titles = list(by)
    out = []
    for p in parsed:
        k = norm(p["title"])
        if k in by:
            out.append((by[k], "exact"))
            continue
        near = difflib.get_close_matches(k, titles, n=1, cutoff=CLOSE)
        out.append((by[near[0]], "close") if near else (None, None))
    return out


def import_document(db: Session, bot: Chatbot, data: bytes, actor: str, replace: bool = False) -> dict:
    """Load the chatbot's Word document. Only into an empty chatbot KB, unless replace=True (which starts it over;
    published versions are kept)."""
    have = db.scalar(select(func.count()).select_from(CbEntry).where(CbEntry.chatbot_id == bot.id)) or 0
    if have and not replace:
        raise CbError("The chatbot KB already has entries. Start over to load the document again.")
    parsed = parse(data)
    if have:
        db.execute(delete(CbEntry).where(CbEntry.chatbot_id == bot.id))
        db.execute(delete(CbCategory).where(CbCategory.chatbot_id == bot.id))
        db.flush()
    sn_cats = _sn_cats(db, bot.id)
    articles = list(db.scalars(select(SnArticle).where(SnArticle.chatbot_id == bot.id, SnArticle.status.in_(LIVE_ARTICLE),
                                                       SnArticle.content.is_not(None)).order_by(SnArticle.id)))
    matches = match_articles(parsed, articles)
    stats = {"entries": len(parsed), "matched": 0, "matched_close": 0, "grouped_by_ai": 0, "unlinked": 0, "categories": 0}
    rows: list[CbEntry] = []
    loose = []
    for i, (p, (a, how)) in enumerate(zip(parsed, matches)):
        e = CbEntry(chatbot_id=bot.id, status="live", title=p["title"], content=p["content"], doc_content=p["content"], doc_opener=p.get("opener"),
                    position=p["position"])
        if a is not None:
            e.sn_article_id, e.match = a.id, how
            e.synced_title, e.synced_content = article_text(a)           # in step as of now: only later changes flow
            e.category_id = target_category(db, bot, a.category_id, "Title match").id
            stats["matched"] += 1
            stats["matched_close"] += how == "close"
        else:
            loose.append({"i": i, "title": p["title"], "content": p["content"]})
        rows.append(e)
    existing = {c.name.lower(): c for c in db.scalars(select(CbCategory).where(CbCategory.chatbot_id == bot.id))}
    pos = max((c.position for c in existing.values()), default=-1)
    for g in group_with_ai(loose, sn_cats):
        mirror = sn_cats.get(g["sn_category_ids"][0]) if len(g["sn_category_ids"]) == 1 else None
        if mirror is not None and norm(mirror.path) == norm(g["name"]):
            cat = target_category(db, bot, mirror.id, "AI")               # the AI filed them under an official category
        else:
            cat = existing.get(g["name"].lower())
            if cat is None:
                pos += 1
                cat = CbCategory(chatbot_id=bot.id, name=g["name"], origin="document", sn_category_ids=g["sn_category_ids"], linked_by=g["by"], position=pos)
                db.add(cat)
                db.flush()
                existing[g["name"].lower()] = cat
        for i in g["idx"]:
            rows[i].category_id = cat.id
        stats["grouped_by_ai" if g["by"] == "AI" else "unlinked"] += len(g["idx"])
    db.add_all(rows)
    db.flush()
    for e in rows:
        log(db, e, "imported", actor, match=e.match, article_id=e.sn_article_id)
    # order the categories the way their first entry appears in the document
    first: dict[int, int] = {}
    for e in rows:
        if e.category_id is not None:
            first.setdefault(e.category_id, e.position)
    for n, (cid, _) in enumerate(sorted(first.items(), key=lambda x: x[1])):
        db.get(CbCategory, cid).position = n
    stats["categories"] = len(first)
    record(db, bot.id, "import", actor, f"Loaded the chatbot document: {stats['entries']} entries in {stats['categories']} categories; "
           f"{stats['matched']} follow a KB Curation article", **stats)
    db.commit()
    return stats


# ── changes arriving from KB Curation ────────────────────────────────────────────────────────────────────────────

def _propose(e: CbEntry, kind: str, title: str | None, content: str | None, reason: str, src: tuple[str, str] | None) -> None:
    e.p_kind, e.p_title, e.p_content, e.p_reason, e.p_edited = kind, title, content, reason, False
    e.p_source_title, e.p_source_content = src if src else (None, None)
    e.detected_at = now()


def article_changed(db: Session, a: SnArticle, actor: str = "KB Curation", allow_new: bool = True) -> list[CbEntry]:
    """Call after an article's published text or state changed. Proposes the matching change for the chatbot KB:
    an update to the entries that follow it, a new entry when none does, a removal when it was retired."""
    bot = db.get(Chatbot, a.chatbot_id)
    if bot.direct_feed:                                       # no chatbot KB of its own: the release is what the chatbot reads
        return []
    entries = list(db.scalars(select(CbEntry).where(CbEntry.sn_article_id == a.id).order_by(CbEntry.id)))
    touched: list[CbEntry] = []
    if a.status == "retired":
        for e in entries:
            if e.status == "live" and e.p_kind != "remove":
                _propose(e, "remove", None, None, "The article was retired in KB Curation.", None)
                log(db, e, "proposed_remove", actor, article_id=a.id)
                touched.append(e)
            elif e.status == "proposed":                  # a new entry nobody approved yet: nothing to remove
                e.status = "declined"
                clear_proposal(e)
                log(db, e, "withdrawn", actor, article_id=a.id)
        return touched
    if a.status not in LIVE_ARTICLE or a.content is None:
        return touched
    title, content = article_text(a)
    if not entries:
        if allow_new and not is_internal(a) and content:
            e = CbEntry(chatbot_id=bot.id, status="proposed", sn_article_id=a.id, match="new",
                        category_id=target_category(db, bot, a.category_id).id, position=1_000_000 + a.id)
            _propose(e, "new", title, content, "Published in KB Curation; not in the chatbot KB yet.", (title, content))
            db.add(e)
            db.flush()
            log(db, e, "proposed_new", actor, article_id=a.id)
            touched.append(e)
        return touched
    for e in entries:
        if e.status in ("removed", "declined"):
            continue                                      # a reviewer said no: only "Suggest adding" brings it back
        if e.status == "proposed":
            if not e.p_edited:
                _propose(e, "new", title, content, e.p_reason or "Published in KB Curation.", (title, content))
                touched.append(e)
            continue
        if e.p_kind == "remove":                          # retired, then published again
            clear_proposal(e)
            log(db, e, "removal_withdrawn", actor, article_id=a.id)
        if (e.synced_title, e.synced_content) == (title, content):
            continue
        merged, kept = merge_delta(e.content or "", e.synced_content, content)
        new_title = title if (e.synced_title or "") != title else e.title
        if (new_title, merged) == (e.title, e.content):   # the change is already in the entry (or does not touch it)
            e.synced_title, e.synced_content = title, content
            if has_proposal(e) and not e.p_edited:
                clear_proposal(e)
            continue
        if has_proposal(e) and e.p_edited:                # keep what the reviewer typed; remember the newer source
            e.p_source_title, e.p_source_content = title, content
            continue
        _propose(e, "update", new_title, merged,
                 "The article changed in KB Curation." if kept else
                 "The article changed in KB Curation. This entry's wording differs from the article, so the article's text is proposed in full.",
                 (title, content))
        log(db, e, "proposed_update", actor, article_id=a.id, kept_wording=kept)
        touched.append(e)
    return touched


def sync_all(db: Session, bot: Chatbot, actor: str) -> dict:
    """Compare every entry that follows an article with that article now (covers changes that came in without a
    person publishing, such as a ServiceNow import)."""
    ids = set(db.scalars(select(CbEntry.sn_article_id).where(CbEntry.chatbot_id == bot.id, CbEntry.sn_article_id.is_not(None))))
    n = 0
    for a in db.scalars(select(SnArticle).where(SnArticle.id.in_(ids))):
        n += len(article_changed(db, a, actor, allow_new=False))
    record(db, bot.id, "sync", actor, f"Checked the chatbot KB against KB Curation: {n} change{'s' if n != 1 else ''} to review", proposals=n)
    db.commit()
    return {"checked": len(ids), "proposals": n}


def suggest_article(db: Session, bot: Chatbot, a: SnArticle, actor: str) -> CbEntry:
    """A person asks for a KB Curation article to be added to the chatbot KB (it goes to review like any other change)."""
    if a.chatbot_id != bot.id or a.status not in LIVE_ARTICLE or a.content is None:
        raise CbError("Only a published article can be added.")
    old = list(db.scalars(select(CbEntry).where(CbEntry.sn_article_id == a.id)))
    if any(e.status in ("live", "proposed") for e in old):
        raise CbError("That article is already in the chatbot KB or waiting for review.")
    title, content = article_text(a)
    e = old[0] if old else CbEntry(chatbot_id=bot.id, sn_article_id=a.id, match="new", position=1_000_000 + a.id)
    e.status, e.category_id = "proposed", target_category(db, bot, a.category_id).id
    _propose(e, "new", title, content, f"Added by {actor} from KB Curation.", (title, content))
    db.add(e)
    db.flush()
    log(db, e, "proposed_new", actor, article_id=a.id)
    db.commit()
    return e


# ── review ───────────────────────────────────────────────────────────────────────────────────────────────────────

def approve(db: Session, e: CbEntry, actor: str, note: str = "") -> None:
    if not has_proposal(e):
        raise CbError("Nothing is waiting for review on this entry.")
    kind = e.p_kind
    if kind == "remove":
        old = {"old_title": e.title, "old_content": e.content}
        e.status = "removed"
    else:
        if not (e.p_content or "").strip():
            raise CbError("The entry has no text.")
        old = {"old_title": e.title, "old_content": e.content} if e.content is not None else {}
        e.title, e.content = (e.p_title or e.title or "Untitled").strip(), e.p_content.strip()
        if e.p_source_content is not None:
            e.synced_title, e.synced_content = e.p_source_title, e.p_source_content
        e.status, e.revision = "live", e.revision + 1
    clear_proposal(e)
    e.reviewer, e.reviewed_at = actor, now()
    log(db, e, {"update": "approved_update", "new": "approved_new", "remove": "approved_remove"}[kind], actor, note=note, **old)
    record(db, e.chatbot_id, "approved", actor, {"update": "Approved an update to", "new": "Added", "remove": "Removed"}[kind] + f" “{e.title}”",
           entry_id=e.id, kind=kind)
    db.commit()


def propose_published(db: Session, bot: Chatbot, actor: str) -> int:
    """Every published article that isn't in the chatbot KB yet goes to Chatbot review as a new entry: for a knowledge
    base started from copied articles, which were published before it had a chatbot KB. Returns how many."""
    n = 0
    for a in db.scalars(select(SnArticle).where(SnArticle.chatbot_id == bot.id, SnArticle.status.in_(LIVE_ARTICLE)).order_by(SnArticle.id)):
        n += len(article_changed(db, a, actor))
    db.commit()
    return n


def own_chatbot_kb(db: Session, bot: Chatbot, actor: str) -> CbVersion | None:
    """A knowledge base whose chatbot read each release gets its own chatbot KB, as TTU Online and K-12 have: its
    published articles become the entries of chatbot KB version 1, published at once, so a live chatbot goes on
    answering from the same articles without a gap. From then on a change goes through Chatbot review, the release
    check and Publish. The chatbot's switch is left as it is."""
    if not bot.direct_feed:
        raise CbError(f"{bot.name} already has its own chatbot KB.")
    bot.direct_feed = False
    db.flush()
    propose_published(db, bot, actor)
    for e in list(db.scalars(select(CbEntry).where(CbEntry.chatbot_id == bot.id, CbEntry.status == "proposed").order_by(CbEntry.id))):
        approve(db, e, actor, note="Started the chatbot KB from the published articles")
    record(db, bot.id, "own_chatbot_kb", actor, f"{bot.name} now has its own chatbot KB: changes go through Chatbot review, "
           "the release check and Publish, as for TTU Online and K-12")
    db.commit()
    return publish_version(db, bot, "Started from the published articles", actor) if draft(db, bot)["changes"] else None


def reject(db: Session, e: CbEntry, actor: str, note: str = "") -> None:
    if not has_proposal(e):
        raise CbError("Nothing is waiting for review on this entry.")
    kind, title = e.p_kind, e.title or e.p_title
    if kind == "remove":
        e.sn_article_id, e.match = None, None              # stays in the chatbot KB on its own
    else:
        if e.p_source_content is not None:                 # don't propose this same version again
            e.synced_title, e.synced_content = e.p_source_title, e.p_source_content
        if kind == "new":
            e.status = "declined"
            e.title = e.title or e.p_title
    clear_proposal(e)
    e.reviewer, e.reviewed_at = actor, now()
    log(db, e, {"update": "rejected_update", "new": "rejected_new", "remove": "kept"}[kind], actor, note=note)
    record(db, e.chatbot_id, "rejected", actor, {"update": "Turned down an update to", "new": "Did not add", "remove": "Kept"}[kind] + f" “{title}”",
           entry_id=e.id, kind=kind)
    db.commit()


def edit_proposal(db: Session, e: CbEntry, title: str, content: str, actor: str) -> None:
    if e.p_kind not in ("update", "new"):
        raise CbError("Only a proposed update or new entry can be edited.")
    if not content.strip():
        raise CbError("The entry needs some text.")
    from . import kb_format
    before = e.p_content
    e.p_title, e.p_content, e.p_edited = title.strip() or e.p_title, kb_format.relink(kb_format.tidy(content), before), True
    log(db, e, "edited", actor)
    db.commit()
    if e.p_content != before:
        kb_format.later("cb", e.id, e.p_content, before)


def edit_entry(db: Session, e: CbEntry, title: str, content: str, actor: str) -> None:
    """A person changes an entry's own text directly (no review: it is their decision). It waits in "not published
    yet" until the next chatbot KB version."""
    if e.status != "live":
        raise CbError("Only an entry that is in the chatbot KB can be edited.")
    from . import kb_format
    title, content = (title.strip() or e.title or "Untitled"), kb_format.relink(kb_format.tidy(content), e.content)
    if not content:
        raise CbError("The entry needs some text.")
    if (title, content) == (e.title, e.content):
        return
    old = {"old_title": e.title, "old_content": e.content}
    e.title, e.content, e.revision = title, content, e.revision + 1
    e.reviewer, e.reviewed_at = actor, now()
    if e.p_kind == "update" and not e.p_edited:            # a waiting update was worked out from the old text: work it out again
        clear_proposal(e)
    log(db, e, "edited_live", actor, **old)
    record(db, e.chatbot_id, "edited", actor, f"Edited “{e.title}” in the chatbot KB", entry_id=e.id)
    db.flush()
    if e.sn_article_id and e.p_kind is None:
        a = db.get(SnArticle, e.sn_article_id)
        if a is not None:
            article_changed(db, a, "KB Curation", allow_new=False)
    db.commit()
    kb_format.later("cb", e.id, e.content, old["old_content"])


# ── the chatbot's Word document, while it is still the chatbot's source ───────────────────────────────────────────

def sync_document(db: Session, bot: Chatbot, data: bytes, actor: str = "Chatbot document") -> dict:
    """Bring a newer copy of the chatbot's document straight into the chatbot KB (no review, by the owner's choice):
    changed entries are updated, new ones added and filed, ones no longer in the document removed. Entries that never
    came from the document (added from KB Curation) are left alone. Publishes a new version when anything changed."""
    parsed = parse(data)
    rows = list(db.scalars(select(CbEntry).where(CbEntry.chatbot_id == bot.id, CbEntry.doc_content.is_not(None),
                                                 CbEntry.status.in_(("live", "removed"))).order_by(CbEntry.id)))
    by: dict[str, list[CbEntry]] = {}                          # a title can appear more than once in the document: keep them in order
    for e in sorted(rows, key=lambda e: (e.status != "live", e.position, e.id)):
        by.setdefault(norm(e.title), []).append(e)
    stats = {"updated": 0, "added": 0, "removed": 0, "restored": 0}
    seen: set[int] = set()
    fresh: list[dict] = []
    for p in parsed:
        same = by.get(norm(p["title"])) or []
        e = next((x for x in same if x.doc_content == p["content"]), None) or (same[0] if same else None)
        if e is None:
            fresh.append(p)
            continue
        same.remove(e)
        seen.add(e.id)
        e.position, e.doc_opener = p["position"], p.get("opener")
        if e.status == "removed":                              # back in the document
            e.status, e.content, e.doc_content, e.revision = "live", p["content"], p["content"], e.revision + 1
            log(db, e, "doc_restored", actor)
            stats["restored"] += 1
        elif p["content"] != e.doc_content:
            old = e.content
            # the entry may have been edited here since: carry over only what changed in the document when that is possible
            e.content = p["content"] if e.content == e.doc_content else merge_delta(e.content or "", e.doc_content, p["content"])[0]
            e.doc_content, e.revision = p["content"], e.revision + 1
            log(db, e, "doc_update", actor, old_content=old)
            stats["updated"] += 1
    # a retitled entry: same text under a new title
    leftover = [e for e in rows if e.status == "live" and e.id not in seen]
    for p in list(fresh):
        twin = next((e for e in leftover if e.doc_content == p["content"]), None) or next(
            (e for e in leftover if difflib.SequenceMatcher(None, norm(e.title), norm(p["title"])).ratio() >= CLOSE), None)
        if twin is not None:
            leftover.remove(twin)
            fresh.remove(p)
            seen.add(twin.id)
            old = twin.content
            twin.title, twin.position, twin.doc_opener = p["title"], p["position"], p.get("opener")
            twin.content = p["content"] if twin.content == twin.doc_content else merge_delta(twin.content or "", twin.doc_content, p["content"])[0]
            twin.doc_content, twin.revision = p["content"], twin.revision + 1
            log(db, twin, "doc_update", actor, old_content=old)
            stats["updated"] += 1
    for e in leftover:
        e.status = "removed"
        clear_proposal(e)
        log(db, e, "doc_removed", actor)
        stats["removed"] += 1
    if fresh:
        sn_cats = _sn_cats(db, bot.id)
        articles = list(db.scalars(select(SnArticle).where(SnArticle.chatbot_id == bot.id, SnArticle.status.in_(LIVE_ARTICLE),
                                                           SnArticle.content.is_not(None)).order_by(SnArticle.id)))
        new_rows, loose = [], []
        for i, (p, (a, how)) in enumerate(zip(fresh, match_articles(fresh, articles))):
            e = CbEntry(chatbot_id=bot.id, status="live", title=p["title"], content=p["content"], doc_content=p["content"], doc_opener=p.get("opener"),
                        position=p["position"])
            if a is not None:
                e.sn_article_id, e.match = a.id, how
                e.synced_title, e.synced_content = article_text(a)
                e.category_id = target_category(db, bot, a.category_id, "Title match").id
            else:
                loose.append({"i": i, "title": p["title"], "content": p["content"]})
            new_rows.append(e)
        cats = {c.name.lower(): c for c in db.scalars(select(CbCategory).where(CbCategory.chatbot_id == bot.id))}
        pos = max((c.position for c in cats.values()), default=-1)
        for g in group_with_ai(loose, sn_cats):
            cat = cats.get(g["name"].lower())
            if cat is None:
                pos += 1
                cat = CbCategory(chatbot_id=bot.id, name=g["name"], origin="document", sn_category_ids=g["sn_category_ids"], linked_by=g["by"], position=pos)
                db.add(cat)
                db.flush()
                cats[g["name"].lower()] = cat
            for i in g["idx"]:
                new_rows[i].category_id = cat.id
        db.add_all(new_rows)
        db.flush()
        for e in new_rows:
            log(db, e, "doc_added", actor, match=e.match, article_id=e.sn_article_id)
        stats["added"] = len(new_rows)
    changed = sum(stats.values())
    if changed:
        note = "Chatbot document changed: " + ", ".join(f"{v} {k}" for k, v in stats.items() if v)
        record(db, bot.id, "doc_sync", actor, note, **stats)
        db.commit()
        try:
            stats["version"] = publish_version(db, bot, note, actor).number
        except CbError:
            stats["version"] = None
    else:
        db.commit()
    return stats


def check_document(db: Session, bot: Chatbot, actor: str = "Chatbot document", force: bool = False) -> dict:
    """Download the chatbot's document; when it differs from the last one seen, bring it in (see sync_document)."""
    import requests

    url = kb_doc_url(bot.key)
    if not url:
        raise CbError("No document link is set for this chatbot (KB_DOC_URL_… in backend/.env).")
    src = db.get(CbSource, bot.id) or CbSource(chatbot_id=bot.id)
    db.add(src)
    src.checked_at = now()
    try:
        r = requests.get(url + ("&" if "?" in url else "?") + "download=1", allow_redirects=True, timeout=120)
        r.raise_for_status()
        data = r.content
        if data[:2] != b"PK":
            raise CbError("The link did not return a Word document.")
        cd = r.headers.get("Content-Disposition", "")
        name = cd.split("filename*=")[-1].split("''")[-1] if "filename*=" in cd else cd.split("filename=")[-1] if "filename=" in cd else ""
        src.filename = name.strip().strip("\"'") or src.filename or "document.docx"
    except Exception as e:  # noqa: BLE001 - shown on the page, tried again at the next check
        src.error = str(e)[:300]
        db.commit()
        return {"ok": False, "error": src.error}
    md5 = hashlib.md5(data).hexdigest()
    same = src.md5 == md5
    src.error = None
    out = {"ok": True, "changed": False}
    if not same or force:
        have = db.scalar(select(func.count()).select_from(CbEntry).where(CbEntry.chatbot_id == bot.id)) or 0
        stats = sync_document(db, bot, data, actor) if have else import_document(db, bot, data, actor)
        out.update(changed=bool(have) and any(v for k, v in stats.items() if k != "version"), stats=stats)
        if not same:
            src = db.get(CbSource, bot.id)
            src.md5, src.changed_at = md5, (now() if src.md5 is not None else src.changed_at)
    db.commit()
    return out


# ── a chatbot that reads the knowledge base itself (Chatbot.direct_feed) ──────────────────────────────────────────

def direct_items(v: SnVersion | None, internal: bool = False) -> list[dict]:
    """What the live chatbot gets from a release: every article students may see (Published or Pending retirement,
    and not Internal only), text only, in release order. `internal` gives the other side instead: the Internal only
    articles of the release, which the chatbot is never given."""
    out = []
    for it in (v.items if v else []):
        labels = it.get("labels") or []
        if not labels or labels[0] not in DIRECT_STATES or (INTERNAL in labels) != internal:
            continue
        text = "\n".join(ln for ln in (it.get("content") or "").split("\n") if not IMG.match(ln.strip())).strip()
        if text:
            out.append({"entry_id": it["entry_id"], "title": (it.get("title") or "Untitled").strip(), "content": text, "position": len(out),
                        "number": it.get("number"), "category": it.get("category") or "Uncategorized", "state": labels[0]})
    return out


def direct_kb(v: SnVersion | None, category: str = "", q: str = "", audience: str = "external") -> dict:
    """The chatbot's knowledge base as a page can show it: the entries of the release the live chatbot reads, by
    category, with a search over titles and text. audience "internal" lists the Internal only articles the chatbot
    is not given; "all" lists both, each marked."""
    given, kept = direct_items(v), direct_items(v, internal=True)
    for it in given:
        it["internal"] = False
    for it in kept:
        it["internal"] = True
    items = kept if audience == "internal" else sorted(given + kept, key=lambda it: (it["category"], it["number"] or "")) if audience == "all" else given
    cats: dict[str, int] = {}
    for it in items:
        cats[it["category"]] = cats.get(it["category"], 0) + 1
    words = [w for w in q.lower().split() if w]
    rows = [it for it in items if (not category or it["category"] == category)
            and all(w in (it["title"] + " " + (it["number"] or "") + " " + it["content"]).lower() for w in words)]
    return {"total": len(items), "chars": sum(len(it["content"]) for it in items), "external": len(given), "internal": len(kept),
            "categories": [{"name": n, "entries": c} for n, c in cats.items()],
            "entries": [{"id": it["entry_id"], "number": it["number"], "title": it["title"], "category": it["category"], "state": it["state"],
                         "internal": it["internal"], "chars": len(it["content"]), "excerpt": " ".join(it["content"].split())[:260]} for it in rows]}


RETIRED_NOTICE = ("The article \u201c{title}\u201d{number} was retired and is no longer part of this knowledge base. Answer "
                  "questions about it only from other articles that clearly cover the same thing in the same system. Do not "
                  "describe it from general knowledge or from an article about another system that has a similar feature; "
                  "otherwise say this information is no longer available here, and offer help with something else.")


def retired_notices(v: SnVersion | None) -> list[dict]:
    """The articles a release has as Retired (not Internal only), as short notices for the chatbot. Leaving them out
    was not enough: asked about a retired Blackboard feature, the chatbot found Canvas articles with a feature of the
    same name and described that as Blackboard (Dec 2026). A notice gives the question something true to find."""
    out = []
    for it in (v.items if v else []):
        labels = it.get("labels") or []
        if not labels or labels[0] != "Retired" or INTERNAL in labels:
            continue
        title = (it.get("title") or "").strip()
        if not title:
            continue
        number = f" ({it['number']})" if it.get("number") else ""
        out.append({"entry_id": it["entry_id"], "title": title, "content": RETIRED_NOTICE.format(title=title, number=number),
                    "number": it.get("number"), "category": it.get("category") or "Uncategorized", "state": "Retired"})
    return out


def direct_document(v: SnVersion) -> bytes:
    """A release as the Word document the chatbot reads: one block per article, opened by the same
    "If asked questions about …" line the other chatbots' documents use, then a short notice for each retired one."""
    from .cb_docx import build
    items = direct_items(v)
    notices = retired_notices(v)
    for n in notices:
        n["position"] = len(items)
        items.append(n)
    return build(items)


def source_state(db: Session, bot: Chatbot) -> dict:
    src = db.get(CbSource, bot.id)
    if bot.direct_feed:
        from . import servicenow
        v = servicenow.latest(db, bot)
        return {"configured": False, "watch_minutes": 0, "checked_at": None, "changed_at": None, "error": None,
                "feed_on": bool(src and src.feed_on), "feed_ready": bool(CHATBOT_FEED_TOKEN), "direct": True,
                "version": v.number if v else None, "entries": len(direct_items(v))}
    return {"direct": False, "configured": bool(kb_doc_url(bot.key)), "watch_minutes": KB_DOC_WATCH_MINUTES, "checked_at": src.checked_at if src else None,
            "changed_at": src.changed_at if src else None, "error": src.error if src else None, "feed_on": bool(src and src.feed_on),
            "feed_ready": bool(CHATBOT_FEED_TOKEN)}


def set_feed(db: Session, bot: Chatbot, on: bool, actor: str) -> dict:
    """The internal switch: on, the live chatbot answers from the latest published chatbot KB version; off, from its own
    Word document as before."""
    if on and not CHATBOT_FEED_TOKEN:
        raise CbError("The feed is not set up on this server yet (CHATBOT_FEED_TOKEN).")
    if bot.direct_feed:
        from . import servicenow
        if on and servicenow.latest(db, bot) is None:
            raise CbError("Release a version first.")
    elif on and latest(db, bot) is None:
        raise CbError("Publish a chatbot KB version first.")
    src = db.get(CbSource, bot.id) or CbSource(chatbot_id=bot.id)
    db.add(src)
    if bool(src.feed_on) != on:
        src.feed_on = on
        record(db, bot.id, "feed", actor, ("Turned the live chatbot on: it answers from the latest release" if on else
               "Turned the live chatbot's feed off: it keeps what it has and stops taking new releases") if bot.direct_feed else
               "Switched the live chatbot to the KB Curation chatbot KB" if on else
               "Switched the live chatbot back to its own Word document", on=on)
    db.commit()
    return source_state(db, bot)


def chatbot_document(v: CbVersion) -> bytes:
    """A published version as the Word document the chatbot reads: the same shape as its own document, written so
    the chatbot's reader produces the same text and the same pieces from it (checked against the live documents)."""
    from .cb_docx import build
    return build(sorted(v.items, key=lambda i: (i.get("position", 0), i["entry_id"])), bullets_as_steps=True)


def _watch() -> None:
    while True:
        time.sleep(60)
        try:
            with SessionLocal() as db:
                for bot in db.scalars(select(Chatbot).order_by(Chatbot.id)).all():
                    if not kb_doc_url(bot.key):
                        continue
                    src = db.get(CbSource, bot.id)
                    if src and src.checked_at and (now() - src.checked_at).total_seconds() < KB_DOC_WATCH_MINUTES * 60:
                        continue
                    check_document(db, bot)
        except Exception:  # noqa: BLE001 - never let the watcher die; the next minute tries again
            logging.getLogger(__name__).exception("Chatbot document watcher")


def start_background() -> None:
    if KB_DOC_WATCH_MINUTES > 0:
        threading.Thread(target=_watch, name="cb-doc-watch", daemon=True).start()

def feed_sections(db: Session, bot: Chatbot, v) -> list[dict]:
    """[{opener, title, entry_id, article_id, number}] for the version the chatbot reads, in document order."""
    from .cb_docx import opener_of
    if bot.direct_feed:
        return [{"opener": opener_of(it), "title": it["title"], "entry_id": None, "article_id": it["entry_id"], "number": it.get("number"),
                 **({"retired": True} if it.get("state") == "Retired" else {})}
                for it in direct_items(v) + retired_notices(v)]       # the same blocks, in the same order, as the document
    items = sorted(v.items, key=lambda i: (i.get("position", 0), i["entry_id"]))
    ids = {it.get("article_id") for it in items if it.get("article_id")}
    numbers = dict(db.execute(select(SnArticle.id, SnArticle.number).where(SnArticle.id.in_(ids))).all()) if ids else {}
    return [{"opener": opener_of(it), "title": it["title"], "entry_id": it["entry_id"], "article_id": it.get("article_id"),
             "number": numbers.get(it.get("article_id"))} for it in items]


# ── publish: a snapshot kept in the app ──────────────────────────────────────────────────────────────────────────

def live_items(db: Session, bot: Chatbot) -> list[dict]:
    cats = {c.id: c for c in db.scalars(select(CbCategory).where(CbCategory.chatbot_id == bot.id))}
    rows = db.scalars(select(CbEntry).where(CbEntry.chatbot_id == bot.id, CbEntry.status.in_(IN_KB), CbEntry.content.is_not(None))).all()
    key = lambda e: (cats[e.category_id].position if e.category_id in cats else 10**6, e.position, e.id)
    return [{"entry_id": e.id, "revision": e.revision, "title": e.title, "content": e.content,
             "category": cats[e.category_id].name if e.category_id in cats else UNFILED, "article_id": e.sn_article_id,
             "opener": e.doc_opener, "position": e.position,
             "source_url": None, "labels": [], "secondary": []} for e in sorted(rows, key=key)]


def latest(db: Session, bot: Chatbot) -> CbVersion | None:
    return db.scalar(select(CbVersion).where(CbVersion.chatbot_id == bot.id).order_by(CbVersion.number.desc()).limit(1))


def draft(db: Session, bot: Chatbot) -> dict:
    last = latest(db, bot)
    items = live_items(db, bot)
    changes = web_publish.compare(last.items if last else [], items)
    return {"base_version": last.number if last else None, "next_version": (last.number if last else 0) + 1, "changes": changes,
            "counts": web_publish.counts(changes), "total": len(items), "waiting_review": waiting(db, bot.id)}


_UNPUBLISHED: dict[int, tuple[tuple, int]] = {}


def unpublished(db: Session, bot: Chatbot) -> int:
    """How many approved changes the next chatbot KB version would hold (kept until an entry or the latest version changes)."""
    last = db.scalar(select(func.max(CbVersion.id)).where(CbVersion.chatbot_id == bot.id))
    stamp = db.execute(select(func.max(CbEntry.updated_at), func.count()).where(CbEntry.chatbot_id == bot.id)).one()
    key = (last, stamp[0], stamp[1])
    hit = _UNPUBLISHED.get(bot.id)
    if hit is None or hit[0] != key:
        hit = _UNPUBLISHED[bot.id] = (key, len(draft(db, bot)["changes"]))
    return hit[1]


def publish_version(db: Session, bot: Chatbot, note: str, actor: str) -> CbVersion:
    d = draft(db, bot)
    if not d["changes"]:
        raise CbError("Nothing has changed since the last published version.")
    items = live_items(db, bot)
    v = CbVersion(chatbot_id=bot.id, number=d["next_version"], note=note.strip(), created_by=actor, items=items, changes=d["changes"],
                  stats={**d["counts"], "total": len(items)})
    db.add(v)
    st = v.stats
    record(db, bot.id, "published", actor, f"Published chatbot KB version {v.number}: {st['added']} added, {st['modified']} modified, "
           f"{st['removed']} removed ({st['total']} entries)", version=v.number)
    db.commit()
    from .web_agent import after_release      # a knowledge base with a web chatbot is linked to it at its first version
    after_release(db, bot, actor)
    return v
