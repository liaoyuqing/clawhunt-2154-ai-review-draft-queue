"""AC3: draft activation and its outbox row live in one transaction.

Rolling back after the outbox insert must leave neither row behind.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.support import ENDPOINT, TEST_TOKEN, count_rows


def test_rollback_after_outbox_insert_leaves_zero_rows(db, payload):
    from app.schemas import DraftEnqueueRequest
    from app.services import drafts as draft_service

    request = DraftEnqueueRequest(**payload(gw_request_id="gw-ac3-rollback"))

    with pytest.raises(RuntimeError, match="simulated crash"):
        with db.begin():
            result = draft_service.enqueue_draft(db, request)
            assert result.created is True
            assert len(result.event_ids) == 1
            assert count_rows(db, "drafts") == 1
            assert count_rows(db, "ai_draft_events") == 1
            raise RuntimeError("simulated crash after the outbox row was written")

    assert count_rows(db, "drafts") == 0
    assert count_rows(db, "ai_draft_events") == 0


def test_api_rolls_back_both_tables_when_outbox_write_raises(db, payload, monkeypatch):
    from app.main import app
    from app.services import drafts as draft_service

    real_writer = draft_service.write_outbox_event

    def exploding_writer(session, draft, event_type, reason=None):
        real_writer(session, draft, event_type, reason)
        raise RuntimeError("injected failure after the outbox insert")

    monkeypatch.setattr(draft_service, "write_outbox_event", exploding_writer)

    with TestClient(app, raise_server_exceptions=False) as failing_client:
        failing_client.headers.update({"X-Service-Token": TEST_TOKEN})
        response = failing_client.post(ENDPOINT, json=payload(gw_request_id="gw-ac3-injected"))

    assert response.status_code == 500
    assert count_rows(db, "drafts") == 0
    assert count_rows(db, "ai_draft_events") == 0


def test_effective_draft_and_event_are_committed_together(client, db, payload):
    draft_id = client.post(ENDPOINT, json=payload(gw_request_id="gw-ac3-commit")).json()["draft_id"]

    row = db.execute(
        text(
            "select d.status, e.event_type, e.draft_id from drafts d "
            "join ai_draft_events e on e.draft_id = d.id where d.id = :draft_id"
        ),
        {"draft_id": draft_id},
    ).one()
    assert row.status == "effective"
    assert row.event_type == "ai.draft.effective"
    assert str(row.draft_id) == draft_id


def test_reject_and_expire_write_their_own_event_types(client, db, payload):
    """The requirement names three event types; each state change writes its own row."""
    rejected_id = client.post(
        ENDPOINT,
        json=payload(
            feature_code="review.contract_note",
            requested_level="L1",
            gw_request_id="gw-ac3-rejected",
        ),
    ).json()["draft_id"]
    rejected = client.post(
        f"{ENDPOINT}/{rejected_id}/decision",
        json={"action": "reject", "reviewer_id": "reviewer-1", "reason": "tone"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"

    expired_id = client.post(
        ENDPOINT,
        json=payload(
            feature_code="review.contract_note",
            requested_level="L1",
            gw_request_id="gw-ac3-expired",
        ),
    ).json()["draft_id"]
    expired = client.post(f"{ENDPOINT}/{expired_id}/expire", json={"reason": "stale"})
    assert expired.status_code == 200
    assert expired.json()["status"] == "expired"

    rows = db.execute(text("select event_type, draft_id from ai_draft_events")).all()
    by_draft = {str(row.draft_id): row.event_type for row in rows}
    assert by_draft[str(rejected_id)] == "ai.draft.rejected"
    assert by_draft[str(expired_id)] == "ai.draft.expired"
    assert count_rows(db, "drafts") == 2
    assert count_rows(db, "ai_draft_events") == 2


def test_pending_draft_commits_no_event(client, db, payload):
    response = client.post(
        ENDPOINT,
        json=payload(
            feature_code="review.contract_note",
            requested_level="L1",
            gw_request_id="gw-ac3-pending",
        ),
    )
    assert response.status_code == 201
    assert response.json()["status"] == "pending_review"
    assert count_rows(db, "drafts") == 1
    assert count_rows(db, "ai_draft_events") == 0
