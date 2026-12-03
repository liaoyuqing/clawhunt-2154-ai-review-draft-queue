"""Service credential gate on every internal endpoint."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.support import ENDPOINT, build_payload


def test_missing_token_is_rejected():
    from app.main import app

    with TestClient(app) as anonymous_client:
        response = anonymous_client.post(ENDPOINT, json=build_payload())
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "invalid_service_token"


def test_wrong_token_is_rejected():
    from app.main import app

    with TestClient(app) as anonymous_client:
        anonymous_client.headers.update({"X-Service-Token": "not-the-token"})
        response = anonymous_client.post(ENDPOINT, json=build_payload())
    assert response.status_code == 401


def test_healthz_does_not_need_a_token():
    from app.main import app

    with TestClient(app) as anonymous_client:
        response = anonymous_client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_missing_server_token_answers_503(monkeypatch):
    from app.main import app

    monkeypatch.delenv("REVIEW_SERVICE_TOKEN", raising=False)
    with TestClient(app) as configured_client:
        configured_client.headers.update({"X-Service-Token": "anything"})
        response = configured_client.post(ENDPOINT, json=build_payload())
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "service_token_not_configured"


def test_invalid_org_header_is_a_400(client):
    response = client.post(
        ENDPOINT,
        json=build_payload(),
        headers={"X-Org-Id": "not-a-uuid"},
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_uuid_header"
