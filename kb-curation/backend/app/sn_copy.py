"""Start one chatbot's knowledge base from a category of another's.

ServiceNow keeps the Learning Management System articles as a category inside the Texas Tech Online knowledge base.
This copies that category (its sub-categories, articles and watched web pages) into a chatbot of its own, as it stands
now: reviewed text, states and flags included. The source chatbot is not changed. Safe to run again: categories are
matched by their ServiceNow id, and an article or link already copied is left alone.

    python -m app.sn_copy <from chatbot> <root category sys_id> <to chatbot>
"""
from __future__ import annotations

import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import SessionLocal
from .models import Chatbot, SnArticle, SnCategory, SnLink
from .servicenow import log, record

ARTICLE = ("sys_id", "number", "sn_state", "sn_template", "valid_to", "sn_updated", "source_html", "sn_content", "status", "title", "content",
           "labels", "keywords", "p_title", "p_content", "p_labels", "p_kind", "p_reason", "p_edited", "p_stage", "app_changed",
           "reviewer", "reviewed_at", "revision")
LINK = ("url", "label", "schedule_hours", "last_checked_at", "last_changed_at", "status", "error", "title", "content_hash", "text")


def copy_subtree(db: Session, src: Chatbot, root_sys_id: str, dst: Chatbot, actor: str, include_root: bool = False) -> dict:
    """include_root: the category itself becomes a top-level category of the copy, with its own articles (a category
    made in KB Curation, like Career Learning Academy, often holds its articles directly). Without it, as for LMS, its
    sub-categories become the top level."""
    root = db.scalar(select(SnCategory).where(SnCategory.chatbot_id == src.id, SnCategory.sys_id == root_sys_id))
    if root is None:
        raise ValueError("That category is not in the chatbot to copy from.")
    cats = list(db.scalars(select(SnCategory).where(SnCategory.chatbot_id == src.id)))
    kids: dict[int | None, list[SnCategory]] = {}
    for c in cats:
        kids.setdefault(c.parent_id, []).append(c)
    stats = {"categories": 0, "articles": 0, "articles_skipped": 0, "links": 0}
    have = {c.sys_id: c for c in db.scalars(select(SnCategory).where(SnCategory.chatbot_id == dst.id))}
    cat_map: dict[int, SnCategory] = {}                      # source category id -> its copy

    def place(c: SnCategory, new_parent: SnCategory | None) -> SnCategory:
        row = have.get(c.sys_id)
        if row is None:
            row = SnCategory(chatbot_id=dst.id, sys_id=c.sys_id, name=c.name, path="", active=c.active)
            db.add(row)
            stats["categories"] += 1
        row.parent_id = new_parent.id if new_parent else None
        row.path = f"{new_parent.path} > {c.name}" if new_parent else c.name
        db.flush()
        row.position = len(cat_map)
        cat_map[c.id] = row
        return row

    def walk(parent: SnCategory, new_parent: SnCategory | None) -> None:
        for c in sorted(kids.get(parent.id, []), key=lambda x: (x.position, x.name)):
            walk(c, place(c, new_parent))

    walk(root, place(root, None) if include_root else None)
    done = {a.sys_id or f"#{a.number}" for a in db.scalars(select(SnArticle).where(SnArticle.chatbot_id == dst.id))}
    art_map: dict[int, SnArticle] = {}
    for a in db.scalars(select(SnArticle).where(SnArticle.chatbot_id == src.id, SnArticle.category_id.in_(cat_map)).order_by(SnArticle.id)):
        if (a.sys_id or f"#{a.number}") in done:
            stats["articles_skipped"] += 1
            continue
        b = SnArticle(chatbot_id=dst.id, category_id=cat_map[a.category_id].id, **{f: getattr(a, f) for f in ARTICLE})
        b.p_category_id = cat_map[a.p_category_id].id if a.p_category_id in cat_map else (b.category_id if a.p_category_id else None)
        b.detected_at, b.created_at = a.detected_at, a.created_at
        db.add(b)
        db.flush()
        log(db, b, "copied", actor, source=src.name, article=a.id)
        art_map[a.id] = b
        stats["articles"] += 1
    urls = {(l.category_id, l.url) for l in db.scalars(select(SnLink).where(SnLink.chatbot_id == dst.id))}
    for l in db.scalars(select(SnLink).where(SnLink.chatbot_id == src.id, SnLink.category_id.in_(cat_map)).order_by(SnLink.id)):
        cat = cat_map[l.category_id]
        if (cat.id, l.url) in urls:
            continue
        pinned = art_map.get(l.article_id) if l.article_id else None
        if l.article_id and pinned is None:                   # pinned to an article copied on an earlier run
            src_art = db.get(SnArticle, l.article_id)
            pinned = src_art and db.scalar(select(SnArticle).where(SnArticle.chatbot_id == dst.id, SnArticle.sys_id == src_art.sys_id))
        db.add(SnLink(chatbot_id=dst.id, category_id=cat.id, article_id=pinned.id if pinned else None, created_by=l.created_by,
                      next_run_at=l.next_run_at, **{f: getattr(l, f) for f in LINK}))
        stats["links"] += 1
    record(db, dst.id, "import", actor, f"Copied “{root.name.strip()}” from {src.name}: {stats['articles']} articles, "
           f"{stats['categories']} categories, {stats['links']} web pages", **stats)
    db.commit()
    return stats


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    with SessionLocal() as _db:
        _src, _dst = (_db.scalar(select(Chatbot).where(Chatbot.key == k)) for k in (sys.argv[1], sys.argv[3]))
        if not _src or not _dst:
            sys.exit("No chatbot by that name.")
        print(copy_subtree(_db, _src, sys.argv[2], _dst, "ServiceNow import"))
