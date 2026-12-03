"""Internal endpoints of the AI review draft queue (service credential only)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlalchemy.orm import Session

from app.auth import verify_service_token
from app.db import get_session
from app.models import Draft
from app.schemas import (
    DraftDecisionRequest,
    DraftEnqueueRequest,
    DraftEnqueueResponse,
    DraftExpireRequest,
    DraftStateResponse,
    EffectiveContentResponse,
)
from app.services import drafts as draft_service
from app.services.schema_registry import SchemaViolation

router = APIRouter(prefix="/api/review", tags=["review-drafts"])

SessionDep = Annotated[Session, Depends(get_session)]
AuthDep = Annotated[str, Depends(verify_service_token)]


def _uuid_header(name: str, raw: str | None) -> uuid.UUID | None:
    if raw is None or not raw.strip():
        return None
    try:
        return uuid.UUID(raw.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail={"code": "invalid_uuid_header", "header": name}
        ) from exc


def not_effective_detail(status: str) -> dict[str, str]:
    """Detail body of the 409: every error carries `code`, a state error adds `status`."""
    return {"code": "draft_not_effective", "status": status}


def _enqueue_response(
    draft: Draft, created: bool, event_ids: list[uuid.UUID]
) -> DraftEnqueueResponse:
    return DraftEnqueueResponse(
        draft_id=draft.id,
        status=draft.status,
        final_level=draft.final_level,
        requested_level=draft.requested_level,
        level_reason=draft.level_reason,
        feature_code=draft.feature_code,
        source_type=draft.source_type,
        source_id=draft.source_id,
        schema_id=draft.schema_id,
        schema_version=draft.schema_version,
        gw_request_id=draft.gw_request_id,
        drafter_id=draft.drafter_id,
        idempotent_replay=not created,
        event_ids=event_ids,
        created_at=draft.created_at,
        effective_at=draft.effective_at,
    )


@router.post(
    "/drafts",
    response_model=DraftEnqueueResponse,
    status_code=201,
    responses={
        200: {"description": "gw_request_id replay: the stored draft is returned, no new row"},
        401: {"description": "Missing or wrong X-Service-Token"},
        422: {
            "description": (
                "ai_content does not match schema_id + schema_version; nothing is stored"
            )
        },
        503: {"description": "REVIEW_SERVICE_TOKEN is not configured on the server"},
    },
)
def enqueue_draft(
    payload: DraftEnqueueRequest,
    response: Response,
    session: SessionDep,
    _auth: AuthDep,
    x_org_id: Annotated[str | None, Header()] = None,
    x_site_id: Annotated[str | None, Header()] = None,
) -> DraftEnqueueResponse:
    """Queue one AI draft. Idempotent on gw_request_id: a replay answers 200 with
    the stored draft instead of creating a second row."""
    org_id = _uuid_header("X-Org-Id", x_org_id)
    site_id = _uuid_header("X-Site-Id", x_site_id)
    try:
        result = draft_service.enqueue_draft(session, payload, org_id=org_id, site_id=site_id)
    except SchemaViolation as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": exc.message, "errors": exc.errors},
        ) from exc
    session.commit()
    if not result.created:
        response.status_code = 200
    return _enqueue_response(result.draft, result.created, result.event_ids)


@router.get(
    "/drafts/{draft_id}/effective-content",
    response_model=EffectiveContentResponse,
    responses={
        401: {"description": "Missing or wrong X-Service-Token"},
        404: {"description": "Unknown or soft-deleted draft_id"},
        409: {"description": "Draft status is not effective (pending_review / rejected / expired)"},
    },
)
def read_effective_content(
    draft_id: uuid.UUID, session: SessionDep, _auth: AuthDep
) -> EffectiveContentResponse:
    draft = session.get(Draft, draft_id)
    if draft is None or draft.deleted_at is not None:
        raise HTTPException(status_code=404, detail={"code": "draft_not_found"})
    if draft.status != "effective":
        raise HTTPException(status_code=409, detail=not_effective_detail(draft.status))
    assert draft.effective_at is not None
    return EffectiveContentResponse(
        draft_id=draft.id,
        status=draft.status,
        final_level=draft.final_level,
        schema_id=draft.schema_id,
        schema_version=draft.schema_version,
        feature_code=draft.feature_code,
        source_type=draft.source_type,
        source_id=draft.source_id,
        title=draft.title,
        content=draft.ai_content,
        effective_at=draft.effective_at,
    )


@router.post(
    "/drafts/{draft_id}/decision",
    response_model=DraftStateResponse,
    responses={
        401: {"description": "Missing or wrong X-Service-Token"},
        404: {"description": "Unknown or soft-deleted draft_id"},
        409: {"description": "Draft is not pending_review any more"},
    },
)
def decide_draft(
    draft_id: uuid.UUID,
    payload: DraftDecisionRequest,
    session: SessionDep,
    _auth: AuthDep,
) -> DraftStateResponse:
    """Approve or reject one pending draft; the state change and its outbox row
    are written in a single transaction."""
    try:
        if payload.action == "approve":
            draft, event = draft_service.approve_draft(
                session, draft_id, payload.reviewer_id, payload.reason
            )
        else:
            draft, event = draft_service.reject_draft(
                session, draft_id, payload.reviewer_id, payload.reason
            )
    except draft_service.DraftNotFound as exc:
        raise HTTPException(status_code=404, detail={"code": "draft_not_found"}) from exc
    except draft_service.DraftStateConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "draft_state_conflict", "status": exc.current_status},
        ) from exc
    session.commit()
    return DraftStateResponse(
        draft_id=draft.id,
        status=draft.status,
        final_level=draft.final_level,
        event_id=event.id,
        changed=True,
    )


@router.post(
    "/drafts/{draft_id}/expire",
    response_model=DraftStateResponse,
    responses={
        401: {"description": "Missing or wrong X-Service-Token"},
        404: {"description": "Unknown or soft-deleted draft_id"},
        409: {"description": "Draft is not pending_review any more"},
    },
)
def expire_draft(
    draft_id: uuid.UUID,
    payload: DraftExpireRequest,
    session: SessionDep,
    _auth: AuthDep,
) -> DraftStateResponse:
    try:
        draft, event = draft_service.expire_draft(session, draft_id, payload.reason)
    except draft_service.DraftNotFound as exc:
        raise HTTPException(status_code=404, detail={"code": "draft_not_found"}) from exc
    except draft_service.DraftStateConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "draft_state_conflict", "status": exc.current_status},
        ) from exc
    session.commit()
    return DraftStateResponse(
        draft_id=draft.id,
        status=draft.status,
        final_level=draft.final_level,
        event_id=event.id,
        changed=True,
    )
