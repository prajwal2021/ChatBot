"""Which ElevenLabs voice agent answers from a knowledge base here, and what it was last given (see voice.py)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .models import TS, now


class VoiceLink(Base):
    __tablename__ = "voice_links"
    chatbot_id: Mapped[int] = mapped_column(ForeignKey("chatbots.id", ondelete="CASCADE"), primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(80))
    agent_name: Mapped[str] = mapped_column(String(200), default="")
    doc_id: Mapped[str | None] = mapped_column(String(80))            # the knowledge base document we put on ElevenLabs
    version: Mapped[int | None] = mapped_column(Integer)              # the KB version that document holds
    auto: Mapped[bool] = mapped_column(Boolean, default=False)        # send every new version without being asked
    pushed_by: Mapped[str] = mapped_column(String(80), default="")
    pushed_at: Mapped[datetime | None] = mapped_column(TS)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
