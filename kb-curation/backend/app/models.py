"""Data model.

chatbot -> sources (root URLs) -> pages (every URL found) -> entries (one reviewable piece of knowledge)
crawl_runs / page_events record what each crawl found; kb_versions are immutable published snapshots.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def now() -> datetime:
    return datetime.now(timezone.utc)


TS = DateTime(timezone=True)


class Chatbot(Base):
    __tablename__ = "chatbots"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    gdoc_url: Mapped[str | None] = mapped_column(Text)
    gdoc_synced_version: Mapped[int | None] = mapped_column(Integer)
    gdoc_synced_at: Mapped[datetime | None] = mapped_column(TS)
    gdoc_error: Mapped[str | None] = mapped_column(Text)
    scope_threshold: Mapped[float | None] = mapped_column(Float)     # how close to Ryan's KB an entry must be
    # The live chatbot answers straight from the latest release: every published article that isn't Internal only.
    # No separate chatbot KB, no Chatbot review (see chatbot_kb.direct_items).
    direct_feed: Mapped[bool] = mapped_column(Boolean, default=False)
    support_on: Mapped[bool] = mapped_column(Boolean, default=False)  # the public support site is open (an admin turns it on)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class Source(Base):
    __tablename__ = "sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    url: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(String(120), default="")
    max_pages: Mapped[int] = mapped_column(Integer, default=2500)
    exclude: Mapped[list] = mapped_column(JSONB, default=list)        # path fragments that are never read
    schedule_hours: Mapped[int | None] = mapped_column(Integer)      # None = manual only
    next_run_at: Mapped[datetime | None] = mapped_column(TS)
    last_run_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class CrawlRun(Base):
    __tablename__ = "crawl_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"))
    trigger: Mapped[str] = mapped_column(String(20), default="manual")     # manual | schedule
    status: Mapped[str] = mapped_column(String(12), default="queued")      # queued | running | done | failed
    stage: Mapped[str] = mapped_column(String(20), default="queued")       # discovering | extracting | comparing | done
    progress: Mapped[dict] = mapped_column(JSONB, default=dict)
    stats: Mapped[dict] = mapped_column(JSONB, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(80), default="system")
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    started_at: Mapped[datetime | None] = mapped_column(TS)
    finished_at: Mapped[datetime | None] = mapped_column(TS)


class Page(Base):
    __tablename__ = "pages"
    __table_args__ = (UniqueConstraint("chatbot_id", "url"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"))
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, default="")
    # active | removed | error | skipped | excluded
    # skipped = found but not knowledge (files, templates); excluded = a person chose not to crawl it
    status: Mapped[str] = mapped_column(String(10), default="active", index=True)
    skip_reason: Mapped[str | None] = mapped_column(Text)
    http_status: Mapped[int | None] = mapped_column(Integer)
    depth: Mapped[int] = mapped_column(Integer, default=0)
    found_via: Mapped[str] = mapped_column(String(10), default="link")   # link | sitemap (listed only in sitemap.xml)
    content_hash: Mapped[str | None] = mapped_column(String(64))
    text: Mapped[str | None] = mapped_column(Text)                   # normalized text of the latest crawl
    verdict: Mapped[str | None] = mapped_column(String(8))           # ok | fail (automatic verification)
    checks: Mapped[list] = mapped_column(JSONB, default=list)        # [{name, ok, note}]
    verified_hash: Mapped[str | None] = mapped_column(String(64))    # content the verdict was given for
    keep: Mapped[bool] = mapped_column(Boolean, default=False)       # a person overruled a failed check
    miss_count: Mapped[int] = mapped_column(Integer, default=0)      # consecutive 404/410
    change_count: Mapped[int] = mapped_column(Integer, default=0)
    last_change_kind: Mapped[str | None] = mapped_column(String(10))
    last_run_id: Mapped[int | None] = mapped_column(Integer)
    changed_run_id: Mapped[int | None] = mapped_column(Integer)
    first_seen_at: Mapped[datetime] = mapped_column(TS, default=now)
    last_crawled_at: Mapped[datetime | None] = mapped_column(TS)
    last_changed_at: Mapped[datetime | None] = mapped_column(TS)


class PageEvent(Base):
    """One detected change of a page in one crawl, with the line diff."""
    __tablename__ = "page_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("crawl_runs.id", ondelete="SET NULL"), index=True)
    kind: Mapped[str] = mapped_column(String(10))                    # new | changed | removed | restored
    added: Mapped[int] = mapped_column(Integer, default=0)
    removed: Mapped[int] = mapped_column(Integer, default=0)
    diff: Mapped[list] = mapped_column(JSONB, default=list)          # [{t: "+"|"-"|" "|"@", s: line}]
    created_at: Mapped[datetime] = mapped_column(TS, default=now, index=True)


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = (UniqueConstraint("chatbot_id", "key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(60))
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text, default="")
    keywords: Mapped[list] = mapped_column(JSONB, default=list)
    color: Mapped[str] = mapped_column(String(12), default="slate")
    position: Mapped[int] = mapped_column(Integer, default=0)


class Entry(Base):
    """One piece of knowledge taken from one section of a page.

    title/content/category_id/secondary_ids/labels = the approved values (None until first approval).
    p_* = what the latest crawl proposes; empty when nothing is waiting for review.
    status: new | changed | removal | approved | rejected | removed
    """
    __tablename__ = "entries"
    __table_args__ = (Index("ix_entries_bot_status", "chatbot_id", "status"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    page_id: Mapped[int | None] = mapped_column(ForeignKey("pages.id", ondelete="SET NULL"), index=True)
    key: Mapped[str] = mapped_column(String(200))                    # stable id of the section within the page
    position: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(10), default="new")
    title: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[int | None] = mapped_column(Integer)
    secondary_ids: Mapped[list] = mapped_column(JSONB, default=list)
    labels: Mapped[list] = mapped_column(JSONB, default=list)
    p_title: Mapped[str | None] = mapped_column(Text)
    p_content: Mapped[str | None] = mapped_column(Text)
    p_category_id: Mapped[int | None] = mapped_column(Integer)
    p_secondary_ids: Mapped[list] = mapped_column(JSONB, default=list)
    p_labels: Mapped[list] = mapped_column(JSONB, default=list)
    p_edited: Mapped[bool] = mapped_column(Boolean, default=False)   # reviewer edited the proposal
    source_hash: Mapped[str | None] = mapped_column(String(64))      # hash of the section as last seen on the site
    rejected_hash: Mapped[str | None] = mapped_column(String(64))    # a rejected proposal is not proposed again
    duplicate_of: Mapped[int | None] = mapped_column(Integer)        # entry on another page with identical text
    manual_edit: Mapped[bool] = mapped_column(Boolean, default=False)  # approved text differs from the website
    scope_topic_id: Mapped[int | None] = mapped_column(Integer)       # closest topic in the SME's own KB
    scope_score: Mapped[float | None] = mapped_column(Float)          # 0-1 similarity to that topic
    in_scope: Mapped[bool | None] = mapped_column(Boolean)            # None = not checked yet
    scope_verdict: Mapped[bool | None] = mapped_column(Boolean)       # an AI reading of a borderline entry (None = score decided)
    reviewer: Mapped[str | None] = mapped_column(String(80))
    reviewed_at: Mapped[datetime | None] = mapped_column(TS)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    detected_at: Mapped[datetime] = mapped_column(TS, default=now)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now, onupdate=now)


class Comment(Base):
    __tablename__ = "comments"
    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), index=True)
    author: Mapped[str] = mapped_column(String(80))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class EntryEvent(Base):
    """Audit trail of an entry: detected, edited, approved, rejected, restored..."""
    __tablename__ = "entry_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(Integer, index=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(20))
    actor: Mapped[str] = mapped_column(String(80), default="system")
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class KbVersion(Base):
    """An immutable published snapshot of every approved entry."""
    __tablename__ = "kb_versions"
    __table_args__ = (UniqueConstraint("chatbot_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(80), default="unknown")
    stats: Mapped[dict] = mapped_column(JSONB, default=dict)
    items: Mapped[list] = mapped_column(JSONB, default=list)         # full snapshot
    changes: Mapped[list] = mapped_column(JSONB, default=list)       # what changed vs the previous version
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class Activity(Base):
    """One line per thing somebody (or the schedule) did: the audit history shown in the UI."""
    __tablename__ = "activity"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    area: Mapped[str] = mapped_column(String(12))                    # pages | review | publish | settings
    action: Mapped[str] = mapped_column(String(30))
    actor: Mapped[str] = mapped_column(String(80), default="system")
    summary: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(TS, default=now, index=True)


class ScopeTopic(Base):
    """One topic of the knowledge base the SME maintains by hand ("If asked about X, answer with ...")."""
    __tablename__ = "scope_topics"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(Text)
    group: Mapped[str] = mapped_column(String(60), default="General")
    position: Mapped[int] = mapped_column(Integer, default=0)
    words: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text, default="")


class ScopeChunk(Base):
    __tablename__ = "scope_chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(Integer, index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("scope_topics.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text)
    emb: Mapped[list] = mapped_column(JSONB)


class User(Base):
    """A reviewer who signs in. Created with `python -m app.users add "Name"`; the name is what History shows."""
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)   # opens every KB and manages users
    kb_ids: Mapped[list] = mapped_column(JSONB, default=list)        # chatbot ids a non-admin may open whole
    cat_ids: Mapped[list] = mapped_column(JSONB, default=list)       # sn_categories ids (with subcategories) a non-admin may open
    personal_kb: Mapped[bool] = mapped_column(Boolean, default=True)   # may use Personal KB (admins always may)
    pk_can_create: Mapped[bool] = mapped_column(Boolean, default=True) # may create Personal KB projects (admins always may)
    team_role: Mapped[str | None] = mapped_column(String(10), nullable=True)   # member | manager; None: not on the dev team (Team KB)
    role: Mapped[str] = mapped_column(String(12), default="member")   # admin | kb_owner | member (see users.ROLES); is_admin follows it
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)   # signs in with this or the name
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)   # a password an admin set: change it before anything else
    kb_view_only: Mapped[bool] = mapped_column(Boolean, default=False)   # sees their KBs (releases too) but changes nothing in them
    agentscope: Mapped[bool] = mapped_column(Boolean, default=False)     # may open AgentScope (admins always may)
    oversight: Mapped[bool] = mapped_column(Boolean, default=False)      # may read anyone's Atlas, read-only, for platform monitoring; set by hand, never shown in the UI
    # the team, as Orbit knows it (work_team.py): what they do, who they report to, and their part in how work moves
    title: Mapped[str] = mapped_column(String(80), default="")           # "Developer", "GA Dev", "Director" …
    org_role: Mapped[str | None] = mapped_column(String(10), nullable=True)   # director | scrum | lead | member; None: not on the team
    manager_id: Mapped[int | None] = mapped_column(Integer, nullable=True)    # who they report to
    also_reports_to: Mapped[list] = mapped_column(JSONB, default=list)        # user ids: a second line (straight to the director)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class LoginSession(Base):
    """One signed-in browser. Only a hash of the cookie's token is stored, so a leaked table can't be used to sign in."""
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(TS)


# ── ServiceNow curation ───────────────────────────────────────────────────────
# A one-time import of ServiceNow knowledge articles, kept up to date from web pages ("links") that a person
# attaches to a category. Separate from the website crawl above: its own review queue and published versions.

class SnCategory(Base):
    __tablename__ = "sn_categories"
    __table_args__ = (UniqueConstraint("chatbot_id", "sys_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    sys_id: Mapped[str] = mapped_column(String(32))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("sn_categories.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(Text)
    path: Mapped[str] = mapped_column(Text)                          # "Parent > Child > Name"
    position: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class SnArticle(Base):
    """One knowledge article (one KB number). status is its ServiceNow-style state; title/content is the published text.
    p_* holds the text of a draft or review article, or a pending change (p_stage) on a published one."""
    __tablename__ = "sn_articles"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("sn_categories.id", ondelete="SET NULL"), index=True)
    sys_id: Mapped[str | None] = mapped_column(String(32), index=True)     # None = proposed by the AI from a link
    number: Mapped[str | None] = mapped_column(String(40))
    sn_state: Mapped[str | None] = mapped_column(String(30))         # workflow state in ServiceNow at import
    sn_template: Mapped[str | None] = mapped_column(String(60))
    valid_to: Mapped[str | None] = mapped_column(String(20))
    sn_updated: Mapped[str | None] = mapped_column(String(30))
    source_html: Mapped[str | None] = mapped_column(Text)            # the article as imported, for reference
    sn_content: Mapped[str | None] = mapped_column(Text)             # the imported text, before anyone changed it
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)   # draft|review|published|pending_retirement|retired
    title: Mapped[str | None] = mapped_column(Text)                  # approved
    content: Mapped[str | None] = mapped_column(Text)
    labels: Mapped[list] = mapped_column(JSONB, default=list)
    keywords: Mapped[list] = mapped_column(JSONB, default=list)     # ServiceNow's keywords ("meta") for the article, as imported
    p_title: Mapped[str | None] = mapped_column(Text)                # proposal waiting for review
    p_content: Mapped[str | None] = mapped_column(Text)
    p_category_id: Mapped[int | None] = mapped_column(Integer)
    p_labels: Mapped[list] = mapped_column(JSONB, default=list)
    p_kind: Mapped[str | None] = mapped_column(String(10))           # import | update | new | remove
    p_reason: Mapped[str | None] = mapped_column(Text)               # why the AI proposed it
    p_link_id: Mapped[int | None] = mapped_column(Integer)
    p_event_id: Mapped[int | None] = mapped_column(Integer)
    p_edited: Mapped[bool] = mapped_column(Boolean, default=False)
    p_stage: Mapped[str | None] = mapped_column(String(10))         # draft|review: stage of a pending change on a published article
    support_shown: Mapped[bool] = mapped_column(Boolean, default=False)   # an SME ticked "Show on support site"
    app_changed: Mapped[bool] = mapped_column(Boolean, default=False)   # a person changed text, flags or state in the app since it came from ServiceNow
    reviewer: Mapped[str | None] = mapped_column(String(80))
    reviewed_at: Mapped[datetime | None] = mapped_column(TS)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)   # who looks after it
    review_due: Mapped[date | None] = mapped_column(Date)            # look at it again by this day
    revision: Mapped[int] = mapped_column(Integer, default=0)
    detected_at: Mapped[datetime] = mapped_column(TS, default=now)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now, onupdate=now)


class SnArticleEvent(Base):
    __tablename__ = "sn_article_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("sn_articles.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(80), default="system")
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class SnLink(Base):
    """A web page that the articles of one category (or one pinned article) are kept in line with."""
    __tablename__ = "sn_links"
    __table_args__ = (UniqueConstraint("category_id", "url"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("sn_categories.id", ondelete="CASCADE"), index=True)
    article_id: Mapped[int | None] = mapped_column(ForeignKey("sn_articles.id", ondelete="SET NULL"))
    url: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(String(120), default="")
    schedule_hours: Mapped[int | None] = mapped_column(Integer, default=24)
    next_run_at: Mapped[datetime | None] = mapped_column(TS)
    last_checked_at: Mapped[datetime | None] = mapped_column(TS)
    last_changed_at: Mapped[datetime | None] = mapped_column(TS)
    status: Mapped[str] = mapped_column(String(12), default="pending")   # pending|ok|error|checking
    error: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str | None] = mapped_column(String(64))
    text: Mapped[str | None] = mapped_column(Text)                   # page text at the last check
    created_by: Mapped[str] = mapped_column(String(80), default="system")
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class SnLinkEvent(Base):
    """One check of a link that found something: the page diff and what the AI decided to do about it."""
    __tablename__ = "sn_link_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(Integer, index=True)
    link_id: Mapped[int] = mapped_column(ForeignKey("sn_links.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))                    # baseline | changed | audit | error
    trigger: Mapped[str] = mapped_column(String(12), default="manual")
    actor: Mapped[str] = mapped_column(String(80), default="system")
    added: Mapped[int] = mapped_column(Integer, default=0)
    removed: Mapped[int] = mapped_column(Integer, default=0)
    diff: Mapped[list] = mapped_column(JSONB, default=list)
    decisions: Mapped[list] = mapped_column(JSONB, default=list)     # [{action, article_id, title, reason}]
    summary: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS, default=now, index=True)


class SnVersion(Base):
    __tablename__ = "sn_versions"
    __table_args__ = (UniqueConstraint("chatbot_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(80), default="unknown")
    stats: Mapped[dict] = mapped_column(JSONB, default=dict)
    items: Mapped[list] = mapped_column(JSONB, default=list)
    changes: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class SnAsset(Base):
    """An image copied from a ServiceNow attachment; the file lives under DATA_DIR/servicenow/assets."""
    __tablename__ = "sn_assets"
    sys_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    content_type: Mapped[str] = mapped_column(String(80))
    size: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


# ── Chatbot KB: what the chatbot itself answers from, fed by published KB Curation articles ──────────────────────

class CbCategory(Base):
    """A category of the chatbot's knowledge base, linked to the KB Curation (ServiceNow) categories it follows."""
    __tablename__ = "cb_categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(10), default="curation")   # curation: mirrors a KB Curation category | document: a group from the chatbot document
    sn_category_ids: Mapped[list] = mapped_column(JSONB, default=list)    # sn_categories ids it follows (their subcategories too)
    linked_by: Mapped[str] = mapped_column(String(80), default="system")  # who set the links last: "AI", "Title match" or a person
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class CbEntry(Base):
    """One piece of the chatbot's knowledge base. title/content is what the chatbot KB says today; p_* is a change
    waiting for a reviewer (an update or removal of this entry, or a new entry that is not live yet)."""
    __tablename__ = "cb_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("cb_categories.id", ondelete="SET NULL"), index=True)
    sn_article_id: Mapped[int | None] = mapped_column(ForeignKey("sn_articles.id", ondelete="SET NULL"), index=True)   # the KB Curation article it follows
    match: Mapped[str | None] = mapped_column(String(10))            # how it was linked: exact | close | person | new
    status: Mapped[str] = mapped_column(String(10), default="live", index=True)   # live | proposed (new, not live yet) | removed | declined
    title: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str | None] = mapped_column(Text)
    doc_content: Mapped[str | None] = mapped_column(Text)            # the text as it was in the chatbot document, for reference
    doc_opener: Mapped[str | None] = mapped_column(Text)             # its opening line there, word for word ("If asked questions about …")
    synced_title: Mapped[str | None] = mapped_column(Text)           # the article's published text this entry last caught up with
    synced_content: Mapped[str | None] = mapped_column(Text)
    p_kind: Mapped[str | None] = mapped_column(String(10))           # update | new | remove
    p_title: Mapped[str | None] = mapped_column(Text)
    p_content: Mapped[str | None] = mapped_column(Text)
    p_reason: Mapped[str | None] = mapped_column(Text)
    p_source_title: Mapped[str | None] = mapped_column(Text)         # the article text the proposal was made from
    p_source_content: Mapped[str | None] = mapped_column(Text)
    p_edited: Mapped[bool] = mapped_column(Boolean, default=False)
    detected_at: Mapped[datetime | None] = mapped_column(TS)
    reviewer: Mapped[str | None] = mapped_column(String(80))
    reviewed_at: Mapped[datetime | None] = mapped_column(TS)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now, onupdate=now)


class CbEntryEvent(Base):
    __tablename__ = "cb_entry_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("cb_entries.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(80), default="system")
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class CbVersion(Base):
    """A published snapshot of the chatbot KB. Kept in the app; nothing is sent to the live chatbot yet."""
    __tablename__ = "cb_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(80), default="unknown")
    stats: Mapped[dict] = mapped_column(JSONB, default=dict)
    items: Mapped[list] = mapped_column(JSONB, default=list)
    changes: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class CbSource(Base):
    """The chatbot's Word document as last seen by the watcher (one row per chatbot)."""
    __tablename__ = "cb_sources"
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), primary_key=True)
    md5: Mapped[str | None] = mapped_column(String(32))
    checked_at: Mapped[datetime | None] = mapped_column(TS)
    changed_at: Mapped[datetime | None] = mapped_column(TS)          # when a check last found a different document
    error: Mapped[str | None] = mapped_column(Text)
    feed_on: Mapped[bool] = mapped_column(Boolean, default=False)    # the live chatbot answers from the published chatbot KB (see cb_api feed)
    filename: Mapped[str | None] = mapped_column(Text)               # the document's file name, reused so the chatbot's index keeps the same source name


# ── Personal KB: projects of files and notes, and the chats that answer from them. Only the owner and members see a
# project, unless the owner makes it public to everyone signed in. ──

class PkProject(Base):
    """One Personal KB. Its owner is `owner_id`; the teammates are rows of pk_members."""
    __tablename__ = "pk_projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    is_public: Mapped[bool] = mapped_column(Boolean, default=False)       # shown in Other KBs to everyone signed in
    instructions: Mapped[str] = mapped_column(Text, default="")           # the owner's standing instructions to the assistant
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now)


class PkMember(Base):
    """A teammate in a project, with the two things the owner can switch on for them."""
    __tablename__ = "pk_members"
    __table_args__ = (UniqueConstraint("project_id", "user_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("pk_projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    can_upload: Mapped[bool] = mapped_column(Boolean, default=False)      # add files and notes, edit their own
    can_see_chats: Mapped[bool] = mapped_column(Boolean, default=False)   # read everyone's chats in the project
    added_at: Mapped[datetime] = mapped_column(TS, default=now)


class PkSource(Base):
    """One thing a person added to their Personal KB: an uploaded file or a note written here."""
    __tablename__ = "pk_sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("pk_projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)   # who added it
    kind: Mapped[str] = mapped_column(String(8), default="file")          # file | note | web (a link, read again to keep up)
    title: Mapped[str] = mapped_column(Text)
    filename: Mapped[str | None] = mapped_column(Text)                    # the name it was uploaded with
    stored: Mapped[str | None] = mapped_column(Text)                      # where the original is kept, under the data folder
    mime: Mapped[str] = mapped_column(String(120), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(10), default="indexing")   # indexing | ready | error
    error: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text, default="")                   # what was read from it
    chunks: Mapped[int] = mapped_column(Integer, default=0)
    embedded: Mapped[bool] = mapped_column(Boolean, default=False)        # False: found by keywords only
    url: Mapped[str | None] = mapped_column(Text)                         # web: the link it was added with
    checked_at: Mapped[datetime | None] = mapped_column(TS)               # web: last read from the link
    content_hash: Mapped[str] = mapped_column(String(64), default="")     # web: of the text, to tell when the page changed
    summary: Mapped[str] = mapped_column(Text, default="")                # a short AI summary, when the AI is on
    tags: Mapped[list] = mapped_column(JSONB, default=list)               # the person's own labels, to filter the list
    progress: Mapped[dict] = mapped_column(JSONB, default=dict)           # while it's being read: {stage, done, total}
    ocr: Mapped[bool] = mapped_column(Boolean, default=False)             # its text came from pictures of pages
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now)


class PkChunk(Base):
    """A passage of a source, as the search finds it: its words, and its embedding when the AI is on."""
    __tablename__ = "pk_chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("pk_sources.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("pk_projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    position: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary)          # float32 bytes


class PkChat(Base):
    __tablename__ = "pk_chats"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("pk_projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)   # whose chat
    visitor: Mapped[bool] = mapped_column(Boolean, default=False)         # asked as a visitor of a public project: private to them
    about: Mapped[str | None] = mapped_column(String(20))                 # Team KB: everyone | manager | member | user:<id>; None: a project chat
    title: Mapped[str] = mapped_column(Text, default="New chat")
    starred: Mapped[bool] = mapped_column(Boolean, default=False)         # pinned to the top of its owner's Starred list
    share_token: Mapped[str | None] = mapped_column(String(40), unique=True)   # set: readable by anyone signed in with the link
    shared_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now)


class PkMessage(Base):
    __tablename__ = "pk_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("pk_chats.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    role: Mapped[str] = mapped_column(String(10))                         # user | assistant
    content: Mapped[str] = mapped_column(Text)
    citations: Mapped[list] = mapped_column(JSONB, default=list)          # [{n, source_id, title, snippet}]
    source_ids: Mapped[list] = mapped_column(JSONB, default=list)         # what the question was asked of; empty = everything
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)               # assistant: {steps, thinking, ask, saved, followups} (assistant.py)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class TryLog(Base):
    """One question asked of the live chatbot with "Try in chatbot", and what it answered: the widget's history."""
    __tablename__ = "try_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int | None] = mapped_column(Integer, index=True)
    actor: Mapped[str] = mapped_column(String(80), default="")
    article_id: Mapped[int | None] = mapped_column(ForeignKey("sn_articles.id", ondelete="SET NULL"))
    entry_id: Mapped[int | None] = mapped_column(ForeignKey("cb_entries.id", ondelete="SET NULL"))
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text, default="")
    verdict: Mapped[str | None] = mapped_column(String(8))       # uses | partly | no, when asked from an article
    reason: Mapped[str] = mapped_column(Text, default="")
    seconds: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(TS, default=now, index=True)


# ── Public support site: what visitors send about the published articles, and the SMEs' answers ──

class SpFeedback(Base):
    """Something a visitor sent from the support site. kind: comment (public, on an article), feedback ("not helpful" with
    a reason, only SMEs see it) or request (the help form; the visitor follows it on a private status page)."""
    __tablename__ = "sp_feedback"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    article_id: Mapped[int | None] = mapped_column(ForeignKey("sn_articles.id", ondelete="SET NULL"), index=True)
    kind: Mapped[str] = mapped_column(String(10), index=True)
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)   # open | addressed
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)                  # taken off the public page by an SME
    name: Mapped[str] = mapped_column(String(80))
    email: Mapped[str] = mapped_column(String(160))                               # never shown on the public site
    phone: Mapped[str] = mapped_column(String(40), default="")
    topic: Mapped[str] = mapped_column(String(80), default="")                    # request: the category picked; feedback: the reason
    subject: Mapped[str] = mapped_column(String(200), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    token: Mapped[str] = mapped_column(String(48), unique=True)                   # the visitor's private link to follow it
    ref: Mapped[str] = mapped_column(String(16), default="")                      # the reference shown to the visitor, e.g. K12-00042
    visitor: Mapped[str] = mapped_column(String(64), default="")                  # hashed address, for rate limits
    log_id: Mapped[str] = mapped_column(String(64), default="", index=True)       # from the chatbot: the answer it was about
    seen: Mapped[bool] = mapped_column(Boolean, default=False)                    # an SME opened it
    addressed_by: Mapped[str | None] = mapped_column(String(80))
    addressed_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now, onupdate=now)


class SpReply(Base):
    """An SME's answer to a comment or request (shown to the visitor), or a note only SMEs see (public False)."""
    __tablename__ = "sp_replies"
    id: Mapped[int] = mapped_column(primary_key=True)
    feedback_id: Mapped[int] = mapped_column(ForeignKey("sp_feedback.id", ondelete="CASCADE"), index=True)
    author: Mapped[str] = mapped_column(String(80))
    body: Mapped[str] = mapped_column(Text)
    public: Mapped[bool] = mapped_column(Boolean, default=True)
    from_visitor: Mapped[bool] = mapped_column(Boolean, default=False)   # a follow-up the visitor added on their status page
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class SpStat(Base):
    """Views and Helpful yes / no of one article on the support site."""
    __tablename__ = "sp_stats"
    article_id: Mapped[int] = mapped_column(ForeignKey("sn_articles.id", ondelete="CASCADE"), primary_key=True)
    views: Mapped[int] = mapped_column(Integer, default=0)
    helpful: Mapped[int] = mapped_column(Integer, default=0)
    not_helpful: Mapped[int] = mapped_column(Integer, default=0)


# Worklog and Orbit keep their tables in work_models; importing it here registers them wherever the models are loaded.
from . import work_models  # noqa: E402,F401
from . import signal_models  # noqa: E402,F401  (Signal: gaps from AgentScope, by topic)
from . import gate_models  # noqa: E402,F401  (release check: test questions and checks per chatbot)
from . import notice_models  # noqa: E402,F401  (the bell: what each person should know about)
from . import voice_models  # noqa: E402,F401  (the ElevenLabs voice agent tied to a knowledge base)


class WebAgent(Base):
    """A web chatbot spun up for one knowledge base: how it introduces itself and what it covers. It answers from that
    knowledge base (the latest release, or the published chatbot KB) through the same feed as the built-in chatbots;
    the chatbot server reads the list of these (GET /api/chatbot-feed) and serves each at /chatbot/chat/<key>."""
    __tablename__ = "web_agents"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), unique=True)
    display_name: Mapped[str] = mapped_column(String(120))
    tagline: Mapped[str] = mapped_column(Text, default="")          # one line under the welcome heading
    greeting: Mapped[str] = mapped_column(Text, default="")         # its answer to "hi"
    covers: Mapped[str] = mapped_column(Text, default="")           # what it answers about, in plain words (becomes its rules)
    contact_phone: Mapped[str] = mapped_column(String(40), default="")
    contact_email: Mapped[str] = mapped_column(String(160), default="")
    contact_url: Mapped[str] = mapped_column(Text, default="")
    suggestions: Mapped[list] = mapped_column(JSONB, default=list)  # starter questions on an empty chat
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str] = mapped_column(String(80), default="unknown")
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now, onupdate=now)
