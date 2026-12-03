"""Outbox writes. Every function here uses the caller's session and transaction.

Nothing in this module commits: the draft row and its ai_draft_events row must
become visible together or not at all.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models import AiDraftEvent, Draft

EVENT_FOR_STATUS = {
    "effective": "ai.draft.effective",
    "rejected": "ai.draft.rejected",
    "expired": "ai.draft.expired",
}


def utcnow() -> datetime:
    return datetime.now(UTC)


def build_payload(
    draft: Draft,
    event_type: str,
    occurred_at: datetime,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "draft_id": str(draft.id),
        "feature_code": draft.feature_code,
        "source_type": draft.source_type,
        "source_id": draft.source_id,
        "schema_id": draft.schema_id,
        "schema_version": draft.schema_version,
        "final_level": draft.final_level,
        "status": draft.status,
        "title": draft.title,
        "occurred_at": occurred_at.isoformat(),
    }
    if extra:
        payload.update(extra)
    return payload


def write_outbox_event(
    session: Session, draft: Draft, event_type: str, reason: str | None = None
) -> AiDraftEvent:
    """Append one outbox row for a draft state change (flush, never commit)."""
    if event_type not in EVENT_FOR_STATUS.values():
        raise ValueError(f"unsupported event_type: {event_type}")
    occurred_at = utcnow()
    extra: dict[str, Any] | None = {"reason": reason} if reason else None
    payload = build_payload(draft, event_type, occurred_at, extra)
    event = AiDraftEvent(
        id=uuid.UUID(str(payload["event_id"])),
        event_type=event_type,
        draft_id=draft.id,
        feature_code=draft.feature_code,
        source_type=draft.source_type,
        source_id=draft.source_id,
        org_id=draft.org_id,
        site_id=draft.site_id,
        payload=payload,
        created_by=draft.created_by,
        available_at=occurred_at,
    )
    session.add(event)
    session.flush()
    return event
