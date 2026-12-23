"""Worklog and Orbit share one model of work (see planning/orbit.md and planning/worklog.md).

Worklog is the tracker (projects, issues, sprints, board, comments, time); Orbit is the god's-eye view fed by Claude
(where each project was left off, next steps, suggestions, sessions). Both read and write the same rows:

- WorkProject: a project with a key ("KBC"). Its members see it; nobody else does. It also carries Orbit's
  "where I left off", next steps and an AI-kept summary.
- WorkIssue: KBC-12. Epic, story, task, bug or subtask (plus idea, question, decision for things that aren't work yet).
- WorkSprint, WorkComment, WorkTime (time logged), WorkUpdate (the project timeline).
- WorkChange: every change, from any screen, chat or Claude session, with what it was before: history and undo.
- Orbit*: what came in from Claude, folders Claude Code runs in, tokens and OAuth for the connector, Orbit's chats.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .models import TS, now

PROJECT_STATUS = ("active", "paused", "done", "archived")
ISSUE_TYPES = ("epic", "story", "task", "bug", "subtask", "idea", "question", "decision")
# One workflow for every project: (id, label, category). Category drives "open", boards and reports.
STATUSES = (("todo", "To Do", "todo"), ("doing", "In Progress", "doing"), ("review", "In Review", "doing"),
            ("blocked", "Blocked", "doing"), ("done", "Done", "done"), ("dropped", "Won't Do", "done"))
STATUS_IDS = tuple(s[0] for s in STATUSES)
OPEN = ("todo", "doing", "review", "blocked")
PRIORITIES = ("Lowest", "Low", "Medium", "High", "Highest")       # 0..4
ROLES = ("viewer", "editor", "admin")
UPDATE_KINDS = ("progress", "decision", "blocker", "note", "handoff")
SPRINT_STATES = ("future", "active", "closed")


class WorkProject(Base):
    __tablename__ = "work_projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(10), unique=True)              # "KBC": issues are KBC-1, KBC-2 …
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)   # the lead
    board: Mapped[str] = mapped_column(String(8), default="scrum")          # scrum (sprints) | kanban
    status: Mapped[str] = mapped_column(String(10), default="active")
    summary: Mapped[str] = mapped_column(Text, default="")                  # Orbit: where it stands, kept current by the AI
    left_off: Mapped[str] = mapped_column(Text, default="")                 # Orbit: "where I left off"
    next_steps: Mapped[list] = mapped_column(JSONB, default=list)           # Orbit: [str]
    color: Mapped[str] = mapped_column(String(9), default="")
    issue_seq: Mapped[int] = mapped_column(Integer, default=0)              # the last issue number given out
    last_activity_at: Mapped[datetime] = mapped_column(TS, default=now, index=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now)


class WorkMember(Base):
    """Someone in a project besides its lead: viewer (reads), editor (works on issues), admin (also members, sprints)."""
    __tablename__ = "work_members"
    __table_args__ = (UniqueConstraint("project_id", "user_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("work_projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(8), default="editor")
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class WorkSprint(Base):
    __tablename__ = "work_sprints"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("work_projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(Text)
    goal: Mapped[str] = mapped_column(Text, default="")
    state: Mapped[str] = mapped_column(String(8), default="future")
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    started_at: Mapped[datetime | None] = mapped_column(TS)
    completed_at: Mapped[datetime | None] = mapped_column(TS)
    snapshot: Mapped[dict] = mapped_column(JSONB, default=dict)             # at start/close: points and issue counts, for reports
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class WorkIssue(Base):
    __tablename__ = "work_issues"
    __table_args__ = (UniqueConstraint("project_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("work_projects.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)                            # KEY-number
    type: Mapped[str] = mapped_column(String(10), default="task")
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(8), default="todo", index=True)
    priority: Mapped[int] = mapped_column(Integer, default=2)               # 0 lowest … 4 highest
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    reporter_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    labels: Mapped[list] = mapped_column(JSONB, default=list)
    points: Mapped[float | None] = mapped_column(Float)                     # story points
    estimate_minutes: Mapped[int | None] = mapped_column(Integer)
    sprint_id: Mapped[int | None] = mapped_column(ForeignKey("work_sprints.id", ondelete="SET NULL"), index=True)
    epic_id: Mapped[int | None] = mapped_column(ForeignKey("work_issues.id", ondelete="SET NULL"), index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("work_issues.id", ondelete="CASCADE"), index=True)   # subtasks
    depends_on: Mapped[list] = mapped_column(JSONB, default=list)          # issue ids that block this one
    due: Mapped[date | None] = mapped_column(Date)
    rank: Mapped[float] = mapped_column(Float, default=0, index=True)       # order in the backlog and on the board
    created_by: Mapped[str] = mapped_column(String(120), default="")
    session_id: Mapped[int | None] = mapped_column(Integer)                 # the Claude session it came from, if any
    reviewer_id: Mapped[int | None] = mapped_column(Integer, index=True)    # who checks it when it is In review (default: the assignee's lead)
    requested_by: Mapped[int | None] = mapped_column(Integer)               # who asked for it, when that isn't who wrote it down
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now)
    done_at: Mapped[datetime | None] = mapped_column(TS)


class WorkComment(Base):
    __tablename__ = "work_comments"
    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("work_issues.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(12), default="app")
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    edited_at: Mapped[datetime | None] = mapped_column(TS)


class WorkTime(Base):
    """Time logged on an issue (the work log proper)."""
    __tablename__ = "work_time"
    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("work_issues.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    minutes: Mapped[int] = mapped_column(Integer)
    day: Mapped[date] = mapped_column(Date, index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    origin: Mapped[str] = mapped_column(String(12), default="app")
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class WorkUpdate(Base):
    """One entry on a project's timeline (progress, a decision, a blocker, a hand-off)."""
    __tablename__ = "work_updates"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("work_projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    issue_id: Mapped[int | None] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(10), default="progress")
    text: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(12), default="app")
    session_id: Mapped[int | None] = mapped_column(Integer, index=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=now, index=True)


class WorkChange(Base):
    """One change, with what was there before: an issue's history, the audit trail, and undo."""
    __tablename__ = "work_changes"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    actor: Mapped[str] = mapped_column(String(120))                         # "Prajwal", "Prajwal via Claude Code"
    project_id: Mapped[int | None] = mapped_column(Integer, index=True)
    issue_id: Mapped[int | None] = mapped_column(Integer, index=True)
    ref_id: Mapped[int | None] = mapped_column(Integer)                     # the update / comment / time / sprint / member row
    session_id: Mapped[int | None] = mapped_column(Integer, index=True)
    what: Mapped[str] = mapped_column(String(20))
    before: Mapped[dict] = mapped_column(JSONB, default=dict)
    after: Mapped[dict] = mapped_column(JSONB, default=dict)
    undone: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TS, default=now, index=True)


# ── Orbit: what comes in from Claude, and how Claude gets in ──────────────────

class OrbitSession(Base):
    """Something that came in from Claude: a Claude Code session, an imported claude.ai chat, a log through the
    connector or the app. Sent again (a session that went on), only the new part is read."""
    __tablename__ = "orbit_sessions"
    __table_args__ = (UniqueConstraint("user_id", "origin", "external_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    origin: Mapped[str] = mapped_column(String(12))
    external_id: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(Text, default="")
    folder: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text, default="")
    read_upto: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[str] = mapped_column(Text, default="")
    project_id: Mapped[int | None] = mapped_column(ForeignKey("work_projects.id", ondelete="SET NULL"), index=True)
    status: Mapped[str] = mapped_column(String(10), default="new")          # new | reading | applied | nothing | waiting | error | undone
    note: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now)


class OrbitFolder(Base):
    """A folder Claude Code ran in on someone's computer. Only folders with sync on send their conversations."""
    __tablename__ = "orbit_folders"
    __table_args__ = (UniqueConstraint("user_id", "path"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    path: Mapped[str] = mapped_column(Text)
    sync: Mapped[bool] = mapped_column(Boolean, default=False)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("work_projects.id", ondelete="SET NULL"))
    sessions: Mapped[int] = mapped_column(Integer, default=0)
    last_seen_at: Mapped[datetime] = mapped_column(TS, default=now)


class OrbitToken(Base):
    """A key Claude (or another app) uses for a person: personal access token, or OAuth access/refresh. Hash only."""
    __tablename__ = "orbit_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(8), default="personal")
    name: Mapped[str] = mapped_column(Text, default="")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    prefix: Mapped[str] = mapped_column(String(16), default="")
    client_id: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime | None] = mapped_column(TS)
    last_used_at: Mapped[datetime | None] = mapped_column(TS)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class OrbitOAuthClient(Base):
    __tablename__ = "orbit_oauth_clients"
    client_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(Text, default="")
    redirect_uris: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class OrbitOAuthCode(Base):
    __tablename__ = "orbit_oauth_codes"
    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    redirect_uri: Mapped[str] = mapped_column(Text)
    challenge: Mapped[str] = mapped_column(String(128))
    expires_at: Mapped[datetime] = mapped_column(TS)


class OrbitChat(Base):
    __tablename__ = "orbit_chats"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(Text, default="New chat")
    context: Mapped[dict] = mapped_column(JSONB, default=dict)              # {"projects": [ids], "people": [ids]}; empty = everything
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now)


class OrbitMessage(Base):
    __tablename__ = "orbit_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("orbit_chats.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(10))
    content: Mapped[str] = mapped_column(Text)
    steps: Mapped[list] = mapped_column(JSONB, default=list)
    change_ids: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
