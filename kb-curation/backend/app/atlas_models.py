"""Atlas: a person's map of everything they did in Claude (see planning/atlas.md).

- AtlasThread: one Claude conversation, kept whole (a Claude Code session, a claude.ai chat saved through the connector,
  an imported or pasted one). It only ever grows: what was read stays where it was, so a quote's position holds.
- AtlasChunk: a passage of a thread, as the search finds it.
- AtlasItem: one thing worth remembering from a thread (a decision, a task, an open question, a highlight, a milestone),
  with the exact words it came from and where they are in the thread.
- AtlasProject: the body of work threads belong to, with where it stands, where it was left off and what is next.
- AtlasLink: how one thread relates to another (continues, related, depends on, supersedes, duplicates), and why.

Everything is private to its person: no row here is ever shown to anyone else (Team KB and project members included).
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .models import TS, now

ORIGINS = ("claude_code", "connector", "import", "paste")
THREAD_STATES = ("active", "blocked", "paused", "done")
PROJECT_STATUS = ("active", "paused", "done")
ITEM_KINDS = ("decision", "task", "question", "highlight", "milestone")
# what an item of each kind can be: the first is what it starts as
ITEM_STATUS = {"decision": ("active", "superseded"), "task": ("open", "done", "dropped"), "question": ("open", "answered", "dropped"),
               "highlight": ("",), "milestone": ("",)}
LINK_KINDS = ("continues", "related", "depends_on", "supersedes", "duplicates")
COLORS = ("#2563eb", "#7c3aed", "#0891b2", "#16a34a", "#d97706", "#db2777", "#4f46e5", "#0d9488", "#ca8a04", "#64748b")


class AtlasProject(Base):
    __tablename__ = "atlas_projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, default="")                 # where it stands, kept current from its threads
    left_off: Mapped[str] = mapped_column(Text, default="")
    next_steps: Mapped[list] = mapped_column(JSONB, default=list)          # [str]
    status: Mapped[str] = mapped_column(String(8), default="active")
    color: Mapped[str] = mapped_column(String(9), default="")
    aliases: Mapped[list] = mapped_column(JSONB, default=list)             # Claude project names and folders that belong here
    named_by_person: Mapped[bool] = mapped_column(Boolean, default=False)  # the person named it: the AI leaves the name alone
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now)
    last_activity_at: Mapped[datetime] = mapped_column(TS, default=now, index=True)


class AtlasThread(Base):
    __tablename__ = "atlas_threads"
    __table_args__ = (UniqueConstraint("user_id", "origin", "external_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("atlas_projects.id", ondelete="SET NULL"), index=True)
    origin: Mapped[str] = mapped_column(String(12))
    external_id: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(Text, default="")
    titled_by_person: Mapped[bool] = mapped_column(Boolean, default=False)
    claude_project: Mapped[str] = mapped_column(Text, default="")          # the Claude project it was in, when known
    folder: Mapped[str] = mapped_column(Text, default="")                  # Claude Code: the folder it ran in
    text: Mapped[str] = mapped_column(Text, default="")                    # the whole conversation; grows at the end only
    read_upto: Mapped[int] = mapped_column(Integer, default=0)             # characters of `text` already read for memory
    summary: Mapped[str] = mapped_column(Text, default="")
    state: Mapped[str] = mapped_column(String(8), default="active")
    topics: Mapped[list] = mapped_column(JSONB, default=list)              # [str]
    status: Mapped[str] = mapped_column(String(8), default="queued")       # waiting (not picked) | queued | reading | ready | error
    error: Mapped[str] = mapped_column(Text, default="")
    placed_by_person: Mapped[bool] = mapped_column(Boolean, default=False) # the person chose its project: the AI doesn't move it
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary)           # of its card (title, summary, topics), to find related threads
    drift: Mapped[dict | None] = mapped_column(JSONB, nullable=True)        # how far its subject moved from where it began (atlas.drift)
    shape: Mapped[dict | None] = mapped_column(JSONB, nullable=True)        # Claude Code: how it ran (turns, minutes worked, its agents), from the hook
    messages: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(TS)
    last_at: Mapped[datetime] = mapped_column(TS, default=now, index=True)  # when it last grew
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now)


class AtlasChunk(Base):
    __tablename__ = "atlas_chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("atlas_threads.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    position: Mapped[int] = mapped_column(Integer)
    start: Mapped[int] = mapped_column(Integer)                            # where the passage begins in the thread's text
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary)


class AtlasItem(Base):
    __tablename__ = "atlas_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("atlas_threads.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10), index=True)
    text: Mapped[str] = mapped_column(Text)
    detail: Mapped[str] = mapped_column(Text, default="")
    quote: Mapped[str] = mapped_column(Text, default="")                   # the words in the thread it came from
    at: Mapped[int | None] = mapped_column(Integer)                        # where the quote starts in the thread's text
    verified: Mapped[bool] = mapped_column(Boolean, default=False)         # the quote was found in the thread, word for word
    status: Mapped[str] = mapped_column(String(10), default="")
    note: Mapped[str] = mapped_column(Text, default="")                    # what changed it last ("done in the next session")
    by_person: Mapped[bool] = mapped_column(Boolean, default=False)        # written or edited by the person: a re-read keeps it
    created_at: Mapped[datetime] = mapped_column(TS, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now)


class AtlasLink(Base):
    """`src` relates to `dst`: src continues dst, src depends on dst, src supersedes dst. Related and duplicates read both ways."""
    __tablename__ = "atlas_links"
    __table_args__ = (UniqueConstraint("src_id", "dst_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    src_id: Mapped[int] = mapped_column(ForeignKey("atlas_threads.id", ondelete="CASCADE"), index=True)
    dst_id: Mapped[int] = mapped_column(ForeignKey("atlas_threads.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(12), default="related")
    why: Mapped[str] = mapped_column(Text, default="")
    by_person: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class AtlasAccess(Base):
    """One person let another read their Atlas (read-only). The owner grants and revokes it; the viewer only reads."""
    __tablename__ = "atlas_access"
    __table_args__ = (UniqueConstraint("owner_id", "viewer_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    viewer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class AtlasSetting(Base):
    """One row per person who opened Atlas: what is captured without being asked."""
    __tablename__ = "atlas_settings"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    capture_code: Mapped[bool] = mapped_column(Boolean, default=False)     # keep Claude Code sessions the sync hook sends
    skip_folders: Mapped[list] = mapped_column(JSONB, default=list)        # folders never kept
    updated_at: Mapped[datetime] = mapped_column(TS, default=now)


class AtlasAsk(Base):
    """A question asked of the memory and its answer, so the person can come back to it."""
    __tablename__ = "atlas_asks"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text, default="")
    cites: Mapped[list] = mapped_column(JSONB, default=list)
    score: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(TS, default=now, index=True)
