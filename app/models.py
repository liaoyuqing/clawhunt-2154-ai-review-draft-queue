"""ORM models: review drafts and the ai_draft_events outbox."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

DRAFT_STATUSES = ("pending_review", "effective", "rejected", "expired")
DRAFT_LEVELS = ("L1", "L2", "L3")
EVENT_TYPES = ("ai.draft.effective", "ai.draft.rejected", "ai.draft.expired")

STATUS_LIST_SQL = "status IN ('pending_review','effective','rejected','expired')"
LEVEL_LIST_SQL = "{column} IN ('L1','L2','L3')"
EVENT_TYPE_LIST_SQL = "event_type IN ('ai.draft.effective','ai.draft.rejected','ai.draft.expired')"


class Base(DeclarativeBase):
    pass


class Draft(Base):
    """One AI draft waiting for, or already past, the review gate."""

    __tablename__ = "drafts"
    __table_args__ = (
        UniqueConstraint("gw_request_id", name="uq_drafts_gw_request_id"),
        CheckConstraint(STATUS_LIST_SQL, name="ck_drafts_status"),
        CheckConstraint(
            LEVEL_LIST_SQL.format(column="requested_level"), name="ck_drafts_requested_level"
        ),
        CheckConstraint(LEVEL_LIST_SQL.format(column="final_level"), name="ck_drafts_final_level"),
        Index("ix_drafts_status", "status"),
        Index("ix_drafts_source", "source_type", "source_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    feature_code: Mapped[str] = mapped_column(String(64), nullable=False)
    source_type: Mapped[str] = mapped_column(String(64), nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    ai_content: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    schema_id: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    gw_request_id: Mapped[str] = mapped_column(String(128), nullable=False)
    drafter_id: Mapped[str] = mapped_column(String(128), nullable=False)
    requested_level: Mapped[str] = mapped_column(String(8), nullable=False)
    final_level: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending_review", server_default="pending_review"
    )
    level_reason: Mapped[str] = mapped_column(
        String(64), nullable=False, default="auto_effective", server_default="auto_effective"
    )
    effective_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AiDraftEvent(Base):
    """Outbox row. Written in the same transaction as the draft state change."""

    __tablename__ = "ai_draft_events"
    __table_args__ = (
        CheckConstraint(EVENT_TYPE_LIST_SQL, name="ck_ai_draft_events_event_type"),
        Index(
            "ix_ai_draft_events_pending",
            "available_at",
            postgresql_where=text("published_at IS NULL"),
        ),
        Index("ix_ai_draft_events_draft", "draft_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    draft_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("drafts.id", name="fk_ai_draft_events_draft_id", ondelete="RESTRICT"),
        nullable=False,
    )
    feature_code: Mapped[str] = mapped_column(String(64), nullable=False)
    source_type: Mapped[str] = mapped_column(String(64), nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
