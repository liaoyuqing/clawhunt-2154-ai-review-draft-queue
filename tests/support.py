"""Shared constants for the acceptance tests."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

ENDPOINT = "/api/review/drafts"
TEST_TOKEN = "test-service-token"

VALID_BODY: dict[str, Any] = {
    "feature_code": "review.queue",
    "source_type": "review_task",
    "source_id": "task-8821",
    "title": "Quarterly member renewal summary",
    "ai_content": {
        "summary": "Member renewals are concentrated in the manufacturing segment this quarter.",
        "bullets": [
            "Two members asked for a larger meeting room",
            "One member requested a referral to a logistics partner",
        ],
        "confidence": 0.92,
        "risk_tags": ["pricing"],
    },
    "schema_id": "ai_review.draft",
    "schema_version": 1,
    "gw_request_id": "gw-request-0001",
    "drafter_id": "drafter-17",
    "requested_level": "L1",
}


def build_payload(**overrides: Any) -> dict[str, Any]:
    body = {**VALID_BODY, **overrides}
    return body


def count_rows(session: Session, table: str) -> int:
    return int(session.execute(text(f"select count(*) from {table}")).scalar_one())
