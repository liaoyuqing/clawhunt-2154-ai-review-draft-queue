"""Request and response contracts of the internal review draft endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Level = Literal["L1", "L2", "L3"]


class DraftEnqueueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feature_code: str = Field(min_length=1, max_length=64)
    source_type: str = Field(min_length=1, max_length=64)
    source_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=300)
    ai_content: dict[str, Any]
    schema_id: str = Field(min_length=1, max_length=64)
    schema_version: int = Field(ge=1, le=99)
    gw_request_id: str = Field(min_length=1, max_length=128)
    drafter_id: str = Field(min_length=1, max_length=128)
    requested_level: Level


class DraftEnqueueResponse(BaseModel):
    draft_id: uuid.UUID
    status: str
    final_level: str
    requested_level: str
    level_reason: str
    feature_code: str
    source_type: str
    source_id: str
    schema_id: str
    schema_version: int
    gw_request_id: str
    drafter_id: str
    idempotent_replay: bool
    event_ids: list[uuid.UUID]
    created_at: datetime
    effective_at: datetime | None


class EffectiveContentResponse(BaseModel):
    draft_id: uuid.UUID
    status: str
    final_level: str
    schema_id: str
    schema_version: int
    feature_code: str
    source_type: str
    source_id: str
    title: str
    content: dict[str, Any]
    effective_at: datetime


class DraftDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["approve", "reject"]
    reviewer_id: str = Field(min_length=1, max_length=128)
    reason: str | None = Field(default=None, max_length=500)


class DraftExpireRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


class DraftStateResponse(BaseModel):
    draft_id: uuid.UUID
    status: str
    final_level: str
    event_id: uuid.UUID | None
    changed: bool
