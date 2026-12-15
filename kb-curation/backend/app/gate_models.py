"""Release check tables: each chatbot's test questions, and each check of a KB version against them."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .models import TS, now

EXPECTS = ("answer", "decline")   # answer: should answer as the reference does; decline: should say it can't help / refer


class GateQuestion(Base):
    """One test question for a chatbot, with what a good answer says (reference) or that it should decline."""
    __tablename__ = "gate_questions"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    question: Mapped[str] = mapped_column(Text)
    expect: Mapped[str] = mapped_column(String(10), default="answer")
    reference: Mapped[str] = mapped_column(Text, default="")           # a good answer, or the facts it must contain
    note: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    source: Mapped[str] = mapped_column(String(40), default="added by hand")   # or "chatbot log <date>"
    created_by: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now, onupdate=now)


class GateRun(Base):
    """One check of a KB version: the live one (the baseline) or the draft about to be published.
    fingerprint = sha256 of the exact Word document the chatbot would get, so a draft published unchanged is the
    next baseline. results: [{qid, question, expect, reference, answer, pass, reason, answered, ms, was}]."""
    __tablename__ = "gate_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), index=True)
    target: Mapped[str] = mapped_column(String(10))                    # live | draft
    version: Mapped[int | None] = mapped_column(Integer)               # live: its number; draft: the version it builds on
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(10), default="running") # running | done | failed
    started_by: Mapped[str] = mapped_column(String(80), default="")
    started_at: Mapped[datetime] = mapped_column(TS, default=now)
    finished_at: Mapped[datetime | None] = mapped_column(TS)
    baseline_id: Mapped[int | None] = mapped_column(ForeignKey("gate_runs.id", ondelete="SET NULL"))
    total: Mapped[int] = mapped_column(Integer, default=0)
    done: Mapped[int] = mapped_column(Integer, default=0)
    passed: Mapped[int] = mapped_column(Integer, default=0)
    regressions: Mapped[int] = mapped_column(Integer, default=0)       # passed on the baseline, fail here
    fixed: Mapped[int] = mapped_column(Integer, default=0)             # failed on the baseline, pass here
    error: Mapped[str | None] = mapped_column(Text)
    results: Mapped[list] = mapped_column(JSONB, default=list)
