"""AC2: ai_content that does not fit the named schema answers 422 and persists nothing."""

from __future__ import annotations

import pytest

from tests.support import ENDPOINT, count_rows

GOOD_SUMMARY = "Renewals are concentrated in the manufacturing segment this quarter."


@pytest.mark.parametrize(
    "broken_content",
    [
        {"bullets": ["alpha one", "beta two"], "confidence": 0.9},
        {"summary": "too short", "bullets": ["alpha one", "beta two"], "confidence": 0.9},
        {"summary": GOOD_SUMMARY, "bullets": ["only one bullet"], "confidence": 0.9},
        {"summary": GOOD_SUMMARY, "bullets": ["alpha one", "beta two"], "confidence": 1.4},
        {"summary": GOOD_SUMMARY, "bullets": ["alpha one", "beta two"], "confidence": "high"},
        {
            "summary": GOOD_SUMMARY,
            "bullets": ["alpha one", "beta two"],
            "confidence": 0.9,
            "unexpected_field": "not in schema",
        },
        {
            "summary": GOOD_SUMMARY,
            "bullets": ["alpha one", "beta two"],
            "confidence": 0.5,
            "risk_tags": ["legal"],
        },
    ],
)
def test_invalid_ai_content_returns_422_and_writes_nothing(client, db, payload, broken_content):
    response = client.post(
        ENDPOINT,
        json=payload(ai_content=broken_content, gw_request_id="gw-ac2-invalid"),
    )

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "schema_validation_failed"
    assert detail["errors"]
    assert count_rows(db, "drafts") == 0
    assert count_rows(db, "ai_draft_events") == 0


def test_unknown_schema_id_returns_422(client, db, payload):
    response = client.post(
        ENDPOINT,
        json=payload(schema_id="ai_review.unregistered", gw_request_id="gw-ac2-schema"),
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "schema_not_found"
    assert count_rows(db, "drafts") == 0


def test_unknown_schema_version_returns_422(client, db, payload):
    response = client.post(
        ENDPOINT,
        json=payload(schema_version=9, gw_request_id="gw-ac2-version"),
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "schema_version_not_found"
    assert count_rows(db, "drafts") == 0


def test_schema_v2_requires_sources(client, db, payload):
    without_sources = client.post(
        ENDPOINT,
        json=payload(schema_version=2, gw_request_id="gw-ac2-v2-a"),
    )
    assert without_sources.status_code == 422
    assert without_sources.json()["detail"]["code"] == "schema_validation_failed"

    with_sources = client.post(
        ENDPOINT,
        json=payload(
            schema_version=2,
            gw_request_id="gw-ac2-v2-b",
            ai_content={
                "summary": GOOD_SUMMARY,
                "bullets": ["alpha one", "beta two"],
                "confidence": 0.9,
                "sources": [{"kind": "kb", "ref": "kb-3310"}],
            },
        ),
    )
    assert with_sources.status_code == 201
    assert count_rows(db, "drafts") == 1


def test_rejected_payload_does_not_consume_the_request_id(client, db, payload):
    bad = client.post(
        ENDPOINT,
        json=payload(ai_content={"summary": "nope"}, gw_request_id="gw-ac2-retry"),
    )
    assert bad.status_code == 422
    good = client.post(ENDPOINT, json=payload(gw_request_id="gw-ac2-retry"))
    assert good.status_code == 201
    assert count_rows(db, "drafts") == 1
