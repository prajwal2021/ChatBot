"""Signal's tables: the answers AgentScope judged not good enough (items), grouped into topics per knowledge base."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .models import TS, now

TOPIC_STATUSES = ("open", "filed", "dismissed")


class SignalTopic(Base):
    """What people asked that the assistants couldn't answer well, as one subject ("SAT and ACT testing dates").
    status: open (new or still to act on) | filed (a Worklog issue tracks it) | dismissed (not ours to answer).
    A filed topic whose issue is done shows as resolved; questions that keep arriving after that say whether it is."""
    __tablename__ = "signal_topics"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int | None] = mapped_column(ForeignKey("chatbots.id", ondelete="SET NULL"), index=True)  # None: an agent with no KB here
    title: Mapped[str] = mapped_column(String(200), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    named: Mapped[bool] = mapped_column(Boolean, default=False)         # the AI has titled it since its questions last changed
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)
    centroid: Mapped[bytes | None] = mapped_column(LargeBinary)        # mean embedding of its questions
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("work_issues.id", ondelete="SET NULL"))
    # the article that should answer it (picked by a person, or drafted from the topic), and what the live chatbot
    # said when the topic's questions were last asked again: {at, by, chatbot_version, results, total, fixed, judged}
    article_id: Mapped[int | None] = mapped_column(ForeignKey("sn_articles.id", ondelete="SET NULL"))
    recheck: Mapped[dict] = mapped_column(JSONB, default=dict)
    rechecked_at: Mapped[datetime | None] = mapped_column(TS)
    filed_by: Mapped[str | None] = mapped_column(String(80))
    filed_at: Mapped[datetime | None] = mapped_column(TS)
    dismissed_by: Mapped[str | None] = mapped_column(String(80))
    dismissed_reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now, onupdate=now)


class SignalItem(Base):
    """One answer AgentScope's judge flagged (a KB gap, a missed passage, an incomplete or wrong answer), copied from
    its feed (/signal/items). ext_id is AgentScope's verdict id, so a re-evaluation updates the same row."""
    __tablename__ = "signal_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    ext_id: Mapped[str] = mapped_column(String(64), unique=True)
    trace_id: Mapped[str] = mapped_column(String(160), default="")
    source: Mapped[str] = mapped_column(String(20), default="")          # ttu_chatbot | elevenlabs | numen
    agent: Mapped[str] = mapped_column(String(120), default="")
    chatbot_id: Mapped[int | None] = mapped_column(ForeignKey("chatbots.id", ondelete="SET NULL"), index=True)
    asked_at: Mapped[datetime | None] = mapped_column(TS, index=True)
    question: Mapped[str] = mapped_column(Text, default="")
    answer: Mapped[str] = mapped_column(Text, default="")
    failure_type: Mapped[str] = mapped_column(String(30), default="", index=True)
    root_cause: Mapped[str] = mapped_column(Text, default="")
    suggested_answer: Mapped[str] = mapped_column(Text, default="")
    topic_id: Mapped[int | None] = mapped_column(ForeignKey("signal_topics.id", ondelete="SET NULL"), index=True)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)        # moved by hand: clustering leaves it where it is
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary)
    seen_run: Mapped[int] = mapped_column(Integer, default=0)            # last pull that still listed it
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
