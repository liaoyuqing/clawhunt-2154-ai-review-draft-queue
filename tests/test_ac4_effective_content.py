"""AC4: reading effective-content of a draft that is not effective answers 409."""

from __future__ import annotations

from sqlalchemy import text

from tests.support import ENDPOINT, count_rows


def test_pending_draft_returns_409(client, payload):
    created = client.post(
        ENDPOINT,
        json=payload(
            feature_code="review.contract_note",
            requested_level="L1",
            gw_request_id="gw-ac4-pending",
        ),
    )
    assert created.status_code == 201
    assert created.json()["status"] == "pending_review"
    assert created.json()["final_level"] == "L3"

    response = client.get(f"/api/review/drafts/{created.json()['draft_id']}/effective-content")

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "draft_not_effective", "status": "pending_review"}


def test_effective_draft_returns_the_content(client, payload):
    body = payload(gw_request_id="gw-ac4-effective")
    created = client.post(ENDPOINT, json=body)
    assert created.status_code == 201
    assert created.json()["status"] == "effective"

    response = client.get(f"/api/review/drafts/{created.json()['draft_id']}/effective-content")

    assert response.status_code == 200
    data = response.json()
    assert data["content"] == body["ai_content"]
    assert data["draft_id"] == created.json()["draft_id"]
    assert data["schema_id"] == body["schema_id"]
    assert data["status"] == "effective"


def test_rejected_draft_returns_409(client, db, payload):
    created = client.post(
        ENDPOINT,
        json=payload(
            feature_code="review.sop_draft",
            requested_level="L3",
            gw_request_id="gw-ac4-rejected",
        ),
    ).json()
    assert created["status"] == "pending_review"

    decision = client.post(
        f"/api/review/drafts/{created['draft_id']}/decision",
        json={"action": "reject", "reviewer_id": "reviewer-4", "reason": "source not traced"},
    )
    assert decision.status_code == 200
    assert decision.json()["status"] == "rejected"

    response = client.get(f"/api/review/drafts/{created['draft_id']}/effective-content")
    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "draft_not_effective", "status": "rejected"}
    assert count_rows(db, "ai_draft_events") == 1


def test_approved_draft_becomes_readable(client, db, payload):
    created = client.post(
        ENDPOINT,
        json=payload(
            feature_code="review.contract_note",
            requested_level="L1",
            gw_request_id="gw-ac4-approved",
        ),
    ).json()
    assert (
        client.get(f"/api/review/drafts/{created['draft_id']}/effective-content").status_code == 409
    )

    decision = client.post(
        f"/api/review/drafts/{created['draft_id']}/decision",
        json={"action": "approve", "reviewer_id": "reviewer-9"},
    )
    assert decision.status_code == 200
    assert decision.json()["status"] == "effective"

    response = client.get(f"/api/review/drafts/{created['draft_id']}/effective-content")
    assert response.status_code == 200
    assert response.json()["draft_id"] == created["draft_id"]
    event_types = [
        row[0]
        for row in db.execute(
            text("select event_type from ai_draft_events order by created_at")
        ).all()
    ]
    assert event_types == ["ai.draft.effective"]


def test_expired_draft_returns_409(client, payload):
    created = client.post(
        ENDPOINT,
        json=payload(
            feature_code="review.sop_draft",
            requested_level="L2",
            ai_content={
                "summary": "Draft SOP for onboarding new manufacturing members.",
                "bullets": ["Step one collects the company profile", "Step two books a site visit"],
                "confidence": 0.41,
            },
            gw_request_id="gw-ac4-expired",
        ),
    ).json()
    assert created["status"] == "pending_review"

    expired = client.post(
        f"/api/review/drafts/{created['draft_id']}/expire",
        json={"reason": "review window closed"},
    )
    assert expired.status_code == 200
    assert expired.json()["status"] == "expired"

    response = client.get(f"/api/review/drafts/{created['draft_id']}/effective-content")
    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "draft_not_effective", "status": "expired"}


def test_unknown_draft_returns_404(client):
    response = client.get(
        "/api/review/drafts/00000000-0000-4000-8000-000000000000/effective-content"
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "draft_not_found"


def test_effective_content_rejects_anonymous_callers():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as anonymous_client:
        response = anonymous_client.get(
            "/api/review/drafts/00000000-0000-4000-8000-000000000000/effective-content"
        )
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "invalid_service_token"
