"""Enqueue, review decision and expiry logic for review drafts.

Every function here works on a caller-owned Session and never commits. The HTTP
layer owns the transaction boundary, which is what keeps a draft row and its
ai_draft_events row atomic: if anything raises before commit, PostgreSQL rolls
back both.

Idempotency is enforced by the unique index on drafts.gw_request_id (constraint
uq_drafts_gw_request_id), not by a process-local cache: the insert is written as
INSERT ... ON CONFLICT (gw_request_id) DO NOTHING RETURNING id, so PostgreSQL
resolves a duplicate on the index itself. A conflict returns no row and the
existing draft is read back in the same transaction. There is exactly one
transaction per request and no savepoint, so a failure later in the request
rolls the whole thing back and a retry starts from an empty table.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import Insert, Table, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import AiDraftEvent, Draft
from app.schemas import DraftEnqueueRequest
from app.services.levels import decide
from app.services.outbox import utcnow, write_outbox_event
from app.services.schema_registry import validate_ai_content


class DraftNotFound(Exception):
    """No live draft with that id."""


class DraftInsertRace(Exception):
    """ON CONFLICT reported a duplicate but the row could not be read back."""


class DraftStateConflict(Exception):
    """The draft is not in a state that allows the requested transition."""

    def __init__(self, current_status: str) -> None:
        super().__init__(f"draft status is {current_status}, not pending_review")
        self.current_status = current_status


@dataclass
class EnqueueResult:
    draft: Draft
    created: bool
    event_ids: list[uuid.UUID]


def _load(session: Session, draft_id: uuid.UUID) -> Draft:
    draft = session.get(Draft, draft_id)
    if draft is None or draft.deleted_at is not None:
        raise DraftNotFound(str(draft_id))
    return draft


def _find_by_request_id(session: Session, gw_request_id: str) -> Draft | None:
    return session.execute(
        select(Draft).where(Draft.gw_request_id == gw_request_id)
    ).scalar_one_or_none()


def build_insert_statement(values: dict[str, Any]) -> Insert:
    """INSERT ... ON CONFLICT (gw_request_id) DO NOTHING RETURNING id.

    The unique index uq_drafts_gw_request_id decides the race, so a duplicate
    request yields zero returned rows instead of an IntegrityError and the
    surrounding transaction is never aborted. No savepoint is involved.
    """
    table = cast(Table, Draft.__table__)
    return (
        pg_insert(table)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["gw_request_id"])
        .returning(table.c.id)
    )


def _insert_draft(session: Session, values: dict[str, Any]) -> uuid.UUID | None:
    inserted: uuid.UUID | None = session.execute(
        build_insert_statement(values)
    ).scalar_one_or_none()
    return inserted


def enqueue_draft(
    session: Session,
    payload: DraftEnqueueRequest,
    org_id: uuid.UUID | None = None,
    site_id: uuid.UUID | None = None,
) -> EnqueueResult:
    """Validate, decide the level, insert the draft and (if effective) its event.

    Raises SchemaViolation before touching the database when ai_content does not
    match the named schema.
    """
    validate_ai_content(payload.schema_id, payload.schema_version, payload.ai_content)
    decision = decide(payload.feature_code, payload.requested_level, payload.ai_content)

    now = utcnow()
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "org_id": org_id,
        "site_id": site_id,
        "feature_code": payload.feature_code,
        "source_type": payload.source_type,
        "source_id": payload.source_id,
        "title": payload.title,
        "ai_content": payload.ai_content,
        "schema_id": payload.schema_id,
        "schema_version": payload.schema_version,
        "gw_request_id": payload.gw_request_id,
        "drafter_id": payload.drafter_id,
        "requested_level": payload.requested_level,
        "final_level": decision.final_level,
        "status": decision.status,
        "level_reason": decision.reason,
        "effective_at": now if decision.status == "effective" else None,
        "created_by": payload.drafter_id,
        "created_at": now,
        "updated_at": now,
    }
    inserted_id = _insert_draft(session, values)
    if inserted_id is None:
        # ON CONFLICT DO NOTHING returned no row: another caller already owns
        # this gw_request_id, so replay its draft instead of creating a second.
        existing = _find_by_request_id(session, payload.gw_request_id)
        if existing is None:
            raise DraftInsertRace(payload.gw_request_id)
        return EnqueueResult(draft=existing, created=False, event_ids=[])

    draft = session.execute(select(Draft).where(Draft.id == inserted_id)).scalar_one()

    event_ids: list[uuid.UUID] = []
    if draft.status == "effective":
        event = write_outbox_event(session, draft, "ai.draft.effective")
        event_ids.append(event.id)
    return EnqueueResult(draft=draft, created=True, event_ids=event_ids)


def approve_draft(
    session: Session, draft_id: uuid.UUID, reviewer_id: str, reason: str | None = None
) -> tuple[Draft, AiDraftEvent]:
    draft = _load(session, draft_id)
    if draft.status != "pending_review":
        raise DraftStateConflict(draft.status)
    now = utcnow()
    draft.status = "effective"
    draft.effective_at = now
    draft.updated_at = now
    draft.created_by = draft.created_by or reviewer_id
    event = write_outbox_event(session, draft, "ai.draft.effective", reason)
    return draft, event


def reject_draft(
    session: Session, draft_id: uuid.UUID, reviewer_id: str, reason: str | None = None
) -> tuple[Draft, AiDraftEvent]:
    draft = _load(session, draft_id)
    if draft.status != "pending_review":
        raise DraftStateConflict(draft.status)
    now = utcnow()
    draft.status = "rejected"
    draft.rejected_at = now
    draft.rejection_reason = reason
    draft.updated_at = now
    draft.created_by = draft.created_by or reviewer_id
    event = write_outbox_event(session, draft, "ai.draft.rejected", reason)
    return draft, event


def expire_draft(
    session: Session, draft_id: uuid.UUID, reason: str | None = None
) -> tuple[Draft, AiDraftEvent]:
    draft = _load(session, draft_id)
    if draft.status != "pending_review":
        raise DraftStateConflict(draft.status)
    now = utcnow()
    draft.status = "expired"
    draft.expired_at = now
    draft.updated_at = now
    event = write_outbox_event(session, draft, "ai.draft.expired", reason)
    return draft, event


def draft_snapshot(draft: Draft) -> dict[str, Any]:
    """Plain dict view of a draft, safe to use after the session closes."""
    return {
        "draft_id": draft.id,
        "status": draft.status,
        "final_level": draft.final_level,
        "requested_level": draft.requested_level,
        "level_reason": draft.level_reason,
        "feature_code": draft.feature_code,
        "source_type": draft.source_type,
        "source_id": draft.source_id,
        "schema_id": draft.schema_id,
        "schema_version": draft.schema_version,
        "gw_request_id": draft.gw_request_id,
        "drafter_id": draft.drafter_id,
        "created_at": draft.created_at,
        "effective_at": draft.effective_at,
    }
